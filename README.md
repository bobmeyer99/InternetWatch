# Internet Watch

Checks your internet connection every 30 seconds by connecting to three well-known addresses (1.1.1.1, 8.8.8.8, 9.9.9.9). No account needed.

The internet counts as **down** when all three fail three checks in a row (about a minute or more). It records outage length and how many outages happened today. It does not test name lookup (DNS) or speed.

## Alerts

Use **Set Alert By** on the controller: **No Alert**, **UD Mobile** (the default) or **Pushover**. The alert is sent when the connection returns, and is tried up to three times.

For Pushover, enter `pushover_user_key` and `pushover_api_token` in the settings. If all three Pushover tries fail, the alert is sent to UD Mobile instead. **Send Test Alert** shows Sent, Failed or Alerts Are Off, and never switches to UD Mobile.

## Restarting your router (optional)

The plugin never switches anything itself. It turns **Restart Router** to Yes for 90 seconds at 5, 20 and 50 minutes into an outage (adjustable), and your program does the switching.

You need a smart plug your eisy controls directly (Insteon or Z-Wave, not Wi-Fi) that can handle your router's load. Do not power the eisy from it.

Create a program called **Restart Router**:

    If   'Internet Watch' Restart Router is Yes
    Then Set 'Router Plug' Off
         Wait 30 seconds
         Set 'Router Plug' On
    Else Set 'Router Plug' On

Enable and save it.

**Test with a lamp first:** plug a lamp into the smart plug and press **Test Router Restart**. The lamp should go off, then come back on about 30 seconds later. Only then move the router to the plug. If the plug has a setting for what to do after a power failure, choose On.

With the router on the plug and the program enabled, **Test Router Restart** really does switch your router off.

## License

MIT. See LICENSE.md.
