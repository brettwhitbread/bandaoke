import json, urllib.request, urllib.error, winreg

def saved(name):
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r'Environment') as key:
        return winreg.QueryValueEx(key, name)[0].strip()

try:
    url = saved('BANDAOKE_ROUTING_CONTROL_URL')
    secret = saved('BANDAOKE_ROUTING_CONTROL_SECRET')
    for label, ua in [('Python default', None), ('Browser-style', 'Mozilla/5.0')]:
        headers = {'Authorization': 'Bearer ' + secret, 'Accept': 'application/json'}
        if ua:
            headers['User-Agent'] = ua
        req = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=10) as response:
                obj = json.load(response)
                print(f'{label}: HTTP {response.status}, mode={obj.get("mode")}, live={obj.get("live")}')
        except urllib.error.HTTPError as exc:
            print(f'{label}: HTTP {exc.code}, server={exc.headers.get("Server", "unknown")}, cf-mitigated={exc.headers.get("cf-mitigated", "none")}')
            content_type = exc.headers.get('Content-Type', '')
            print('  Response type:', content_type)
        except Exception as exc:
            print(f'{label}: {type(exc).__name__}: {exc}')
except Exception as exc:
    print(f'Setup error: {type(exc).__name__}: {exc}')
input('Press Enter to close...')
