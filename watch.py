"""Internet connection watcher: checks, outage records, restart signals and alerts."""

import json
import os
import socket
import threading
import time

import requests
import udi_interface

LOGGER = udi_interface.LOGGER

TARGETS = (('1.1.1.1', 443), ('8.8.8.8', 443), ('9.9.9.9', 443))
CHECK_SECONDS = 30
FAILS_FOR_DOWN = 3
SIGNAL_SECONDS = 90  # must stay longer than the router program's 30 second wait
MIN_RESTART_GAP = 600
PUSHOVER_URL = 'https://api.pushover.net/1/messages.json'
NO_ALERT, UD_MOBILE, PUSHOVER = 0, 1, 2
ALERT_WAITS = (30, 60, 240)  # seconds before each try


def ensure(node):
    if getattr(node, '_watch', None) is None:
        node._watch = Watch(node)
    return node._watch


def reachable():
    for target in TARGETS:
        try:
            with socket.create_connection(target, timeout=4):
                return True
        except OSError:
            continue
    return False


def number(value, default, low, high):
    try:
        return max(low, min(high, int(float(value))))
    except (TypeError, ValueError, OverflowError):
        return default


def send_pushover(user, token, title, body):
    """Return None on success, else a message for the user."""
    if not user or not token:
        return 'Enter your Pushover user key and API token in the plugin settings.'
    try:
        reply = requests.post(PUSHOVER_URL, data={'token': token, 'user': user,
                                                  'title': title, 'message': body}, timeout=15)
    except requests.RequestException as ex:
        return 'Could not reach Pushover (%s).' % type(ex).__name__
    if reply.status_code == 200:
        return None
    try:
        detail = ', '.join(reply.json().get('errors') or [])
    except (ValueError, AttributeError, TypeError):
        detail = ''
    return 'Pushover refused the alert: %s' % (detail or 'HTTP %s' % reply.status_code)


def restart_offsets(first, count):
    """Minutes into an outage at which each restart signal is due."""
    offsets = []
    due = first
    for index in range(count):
        offsets.append(due)
        due += 15 if index == 0 else 30
    return offsets


def midnight(now):
    t = time.localtime(now)
    return time.mktime((t.tm_year, t.tm_mon, t.tm_mday, 0, 0, 0, 0, 0, -1))


class Watch:
    id = 'controller'  # helper class, not a node; the generator requires an id

    def __init__(self, node, clock=time.time):
        self.node = node
        self.clock = clock
        self.lock = threading.RLock()
        self.halt = threading.Event()
        self.thread = None
        self.first = 5
        self.max = 3
        self.user = ''
        self.token = ''
        self.fails = 0
        self.first_fail = None
        self.net = 2
        self.path = os.path.join(node.persist_dir, 'state.json')
        self.s = {'method': UD_MOBILE, 'down_since': None, 'tries': 0, 'restart_until': 0, 'last_restart': 0,
                  'last_began': None, 'last_minutes': 0, 'day': '', 'count': 0, 'down_seconds': 0, 'seen': 0}
        try:
            with open(self.path) as handle:
                self.s.update(json.load(handle))
        except (OSError, ValueError):
            pass
        now = self.clock()
        # The plugin was off for a long time during an outage: we do not know when it ended.
        if self.s['down_since'] and now - self.s['seen'] > 600:
            self.close_outage(self.s['seen'])
        if self.s['down_since']:
            self.net = 0

    def configure(self, params):
        with self.lock:
            self.first = number(params.get('first_restart_minutes'), 5, 2, 60)
            self.max = number(params.get('max_restarts'), 3, 0, 6)
            self.user = str(params.get('pushover_user_key') or '').strip()
            self.token = str(params.get('pushover_api_token') or '').strip()

    def start(self):
        self.publish(force=True)
        if self.thread and self.thread.is_alive():
            return
        self.halt.clear()
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def stop(self):
        self.halt.set()

    def run(self):
        next_check = 0
        while not self.halt.is_set():
            try:
                if time.monotonic() >= next_check:
                    ok = reachable()
                    next_check = time.monotonic() + CHECK_SECONDS
                    self.result(ok)
                else:
                    self.publish()
            except Exception as ex:
                LOGGER.error('Internet check failed: %s', ex)
            self.halt.wait(5)

    def result(self, ok):
        with self.lock:
            now = self.clock()
            self.new_day(now)
            if ok:
                self.fails = 0
                self.first_fail = None
                self.net = 1
                if self.s['down_since']:
                    minutes = self.close_outage(now)
                    LOGGER.info('Internet is back after %s minutes', minutes)
                    if self.s['method'] != NO_ALERT:
                        threading.Thread(target=self.alert_back, args=(minutes,), daemon=True).start()
            else:
                self.fails += 1
                if self.first_fail is None:
                    self.first_fail = now
                if not self.s['down_since'] and self.fails >= FAILS_FOR_DOWN:
                    self.s['down_since'] = self.first_fail
                    self.s['tries'] = 0
                    self.s['count'] += 1
                    LOGGER.warning('Internet is down')
                if self.s['down_since']:
                    self.net = 0
                    self.check_restart(now)
            self.s['seen'] = now
            self.save()
            self.publish()

    def check_restart(self, now):
        offsets = restart_offsets(self.first, self.max)
        tries = self.s['tries']
        if tries >= len(offsets) or now - self.s['down_since'] < offsets[tries] * 60:
            return
        if now - self.s['last_restart'] < MIN_RESTART_GAP:
            return
        self.s['tries'] = tries + 1
        self.s['last_restart'] = now
        self.s['restart_until'] = now + SIGNAL_SECONDS
        LOGGER.warning('Router restart signal %s of %s', tries + 1, len(offsets))

    def close_outage(self, end):
        began = self.s['down_since']
        seconds = max(0, end - began)
        self.s['down_seconds'] += max(0, end - max(began, midnight(end)))
        self.s['last_began'] = began
        self.s['last_minutes'] = int(round(seconds / 60.0))
        self.s['down_since'] = None
        self.s['tries'] = 0
        return self.s['last_minutes']

    def new_day(self, now):
        day = time.strftime('%Y-%m-%d', time.localtime(now))
        if day != self.s['day']:
            self.s['day'] = day
            self.s['count'] = 0
            self.s['down_seconds'] = 0

    def values(self):
        now = self.clock()
        self.new_day(now)
        began = self.s['down_since']
        current = (now - began) if began else 0
        today = self.s['down_seconds'] + (now - max(began, midnight(now)) if began else 0)
        return (('NET', self.net, 25), ('RESTART', 1 if now < self.s['restart_until'] else 0, 25),
                ('OUT_NOW', int(current // 60), 45), ('OUT_LAST', self.s['last_minutes'], 45),
                ('OUT_TODAY', self.s['count'], 56), ('DOWN_TODAY', int(today // 60), 45),
                ('TRIES', self.s['tries'], 56), ('ALERT_BY', self.s['method'], 25))

    def publish(self, force=False):
        with self.lock:
            for driver, value, uom in self.values():
                self.node.setDriver(driver, value, uom=uom, force=force)
            began = self.s['last_began']
            text = time.strftime('%b %d %I:%M %p', time.localtime(began)) if began else 'None yet'
            if force or began != getattr(self, 'shown', None):
                self.shown = began
                self.node.setDriver('OUT_WHEN', 1 if began else 0, uom=25, text=text, force=True)

    def save(self):
        try:
            with open(self.path + '.tmp', 'w') as handle:
                json.dump(self.s, handle)
            os.replace(self.path + '.tmp', self.path)
        except OSError as ex:
            LOGGER.error('Could not save state: %s', ex)

    def notice(self, message):
        try:
            if message:
                self.node.poly.Notices['pushover'] = message
            else:
                self.node.poly.Notices.delete('pushover')
        except Exception:
            LOGGER.debug('Notice not changed')

    def set_method(self, value):
        method = int(float(value))
        if method not in (NO_ALERT, UD_MOBILE, PUSHOVER):
            raise ValueError(value)
        with self.lock:
            self.s['method'] = method
            self.save()
            self.publish()
        self.node.setDriver('ALERT_TEST', 0, uom=25)
        if method != PUSHOVER:
            self.notice(None)

    def deliver(self, title, body, fallback=False):
        """Send by the chosen method. Return True if the chosen method worked.

        With fallback, an alert Pushover could not send goes to UD Mobile.
        """
        method = self.s['method']
        try:
            if method == UD_MOBILE:
                self.node.poly.udm_alert(title, body)
                return True
            if method == PUSHOVER:
                error = send_pushover(self.user, self.token, title, body)
                self.notice(error)
                if error is None:
                    return True
                LOGGER.warning('%s', error)
                if fallback:
                    self.node.poly.udm_alert(title, body)
        except Exception as ex:
            LOGGER.error('Alert failed: %s', ex)
        return False

    def alert_back(self, minutes):
        for attempt, wait in enumerate(ALERT_WAITS, 1):
            if self.halt.wait(wait) or self.s['method'] == NO_ALERT:
                return
            last = attempt == len(ALERT_WAITS)
            if self.deliver('Internet is back', 'It was down for about %d minute(s).' % minutes, fallback=last):
                return

    def test_alert(self):
        self.node.setDriver('ALERT_TEST', 0, uom=25, force=True)
        threading.Thread(target=self.run_test, daemon=True).start()

    def run_test(self):
        if self.s['method'] == NO_ALERT:
            result = 3
        else:
            result = 1 if self.deliver('Internet Watch test', 'Your alerts will arrive like this.') else 2
        self.node.setDriver('ALERT_TEST', result, uom=25, force=True)

    def test_restart(self):
        with self.lock:
            self.s['restart_until'] = self.clock() + SIGNAL_SECONDS
            self.save()
            self.publish()

    commands = {'SET_ALERT_METHOD': set_method, 'TEST_ALERT': test_alert, 'TEST_RESTART': test_restart}
