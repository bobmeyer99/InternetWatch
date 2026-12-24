import os
import sys
import tempfile
from unittest.mock import MagicMock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import watch


def make():
    node = MagicMock()
    node.persist_dir = tempfile.mkdtemp()
    now = [1800000000.0]
    w = watch.Watch(node, clock=lambda: now[0])
    w.configure({})
    w.set_method(watch.NO_ALERT)
    return w, now


def run(w, now, ok, seconds):
    signals = []
    for _ in range(seconds // 30):
        before = w.s['last_restart']
        w.result(ok)
        if w.s['last_restart'] != before:
            signals.append(int((now[0] - w.s['down_since']) // 60))
        now[0] += 30
    return signals


def test_short_blip_is_not_an_outage():
    w, now = make()
    run(w, now, False, 60)
    run(w, now, True, 30)
    assert w.s['count'] == 0


def test_three_restarts_then_stop():
    w, now = make()
    assert run(w, now, False, 4 * 3600) == [5, 20, 50]
    run(w, now, True, 30)
    assert w.s['down_since'] is None and w.s['last_minutes'] == 240


def test_zero_restarts():
    w, now = make()
    w.configure({'max_restarts': '0'})
    assert run(w, now, False, 3600) == []


def test_signal_stays_on_after_recovery_and_restart():
    w, now = make()
    run(w, now, False, 330)
    w.result(True)
    again = watch.Watch(w.node, clock=lambda: now[0])
    assert dict((d, v) for d, v, _ in again.values())['RESTART'] == 1
    now[0] += 90
    assert dict((d, v) for d, v, _ in again.values())['RESTART'] == 0


def test_only_the_chosen_method_is_used(monkeypatch):
    pushed = []
    monkeypatch.setattr(watch, 'send_pushover', lambda *a: pushed.append(a))
    w, now = make()
    assert not w.deliver('a', 'b', fallback=True)
    assert not pushed and not w.node.poly.udm_alert.called
    w.set_method(watch.UD_MOBILE)
    assert w.deliver('a', 'b')
    assert not pushed and w.node.poly.udm_alert.call_count == 1
    w.set_method(watch.PUSHOVER)
    assert w.deliver('a', 'b', fallback=True)
    assert len(pushed) == 1 and w.node.poly.udm_alert.call_count == 1


def test_ud_mobile_only_after_last_pushover_try(monkeypatch):
    tries = []
    monkeypatch.setattr(watch, 'send_pushover', lambda *a: tries.append(a) or 'no')
    w, now = make()
    w.set_method(watch.PUSHOVER)
    w.halt = MagicMock()
    w.halt.wait.return_value = False
    w.alert_back(3)
    assert len(tries) == 3
    assert w.node.poly.udm_alert.call_count == 1


def test_no_fallback_when_retry_works(monkeypatch):
    replies = ['no', None]
    monkeypatch.setattr(watch, 'send_pushover', lambda *a: replies.pop(0))
    w, now = make()
    w.set_method(watch.PUSHOVER)
    w.halt = MagicMock()
    w.halt.wait.return_value = False
    w.alert_back(3)
    assert replies == []
    assert not w.node.poly.udm_alert.called


def test_test_alert_never_falls_back(monkeypatch):
    monkeypatch.setattr(watch, 'send_pushover', lambda *a: 'no')
    w, now = make()
    w.set_method(watch.PUSHOVER)
    w.run_test()
    assert not w.node.poly.udm_alert.called
    w.node.setDriver.assert_called_with('ALERT_TEST', 2, uom=25, force=True)


def test_missing_keys_are_reported():
    assert 'user key' in watch.send_pushover('', '', 'a', 'b')
