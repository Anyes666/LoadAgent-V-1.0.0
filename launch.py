"""Start only the independent UI01 services. Keep console open to stop both."""
import json, os, re, shutil, socket, subprocess, sys, time, webbrowser
from pathlib import Path
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parent
NODE_HINT = 'LOADAGENT_NODE_BIN'
# Vite 8.2.0 package.json engines.node = "^20.19.0 || >=22.12.0"
VITE_ENGINES = '^20.19.0 || >=22.12.0'
READY_TIMEOUT = 60
UI_PORT = 8611
API_PORT = 8612


def check_port(port):
    with socket.socket() as s:
        if s.connect_ex(('127.0.0.1', port)) == 0:
            raise SystemExit(f'端口{port}已占用。请核对独立工作台服务，不停止未知进程。')


def node_version(exe):
    try:
        r = subprocess.run([exe, '--version'], capture_output=True, text=True, timeout=10)
        m = re.search(r'v?(\d+)\.(\d+)\.(\d+)', (r.stdout or '').strip())
        return tuple(int(x) for x in m.groups()) if m else None
    except (OSError, subprocess.SubprocessError):
        return None


def engine_ok(v):
    """按 Vite 8 的 engines.node 字面判定；21.x 不在允许范围内。"""
    if not v:
        return False
    major, minor, _ = v
    return (major == 20 and minor >= 19) or (major == 22 and minor >= 12) or major >= 23


def node_candidates():
    """显式覆盖 → 已验证的系统 Node → PATH 兜底；不硬依赖某一台机器。"""
    items = [os.environ.get(NODE_HINT), r'D:\Program Files\nodejs\node.exe', shutil.which('node')]
    return [x for i, x in enumerate(items) if x and x not in items[:i]]


def resolve_node():
    tried = []
    override = os.environ.get(NODE_HINT)
    for exe in node_candidates():
        if not (Path(exe).is_file() or shutil.which(exe)):
            tried.append(f'{exe} (不存在)')
            continue
        v = node_version(exe)
        if engine_ok(v):
            source = 'LOADAGENT_NODE_BIN' if exe == override else ('已验证系统路径' if 'Program Files' in exe else 'PATH')
            return {'exe': exe, 'version': '.'.join(map(str, v)), 'source': source, 'tuple': v}
        tried.append(f'{exe} (版本 {".".join(map(str, v)) if v else "未知"} 不满足 {VITE_ENGINES})')
    raise SystemExit('未找到满足 Vite engines (' + VITE_ENGINES + ') 的 Node：\n'
                     + '\n'.join('  - ' + t for t in tried)
                     + f'\n可用 {NODE_HINT} 显式指定可执行文件。')


def self_check():
    """只读自检：不启动、不重启、不写文件。"""
    vite = ROOT / 'node_modules/vite/bin/vite.js'
    node = resolve_node()
    print('launch.py --check')
    print('  工作区  :', ROOT)
    print('  Node    :', node['exe'])
    print('  版本    : v' + node['version'], '来源', node['source'])
    print('  engines :', VITE_ENGINES, '合规 =', engine_ok(node['tuple']))
    print('  Vite CLI:', vite, '存在 =', vite.exists())
    for port in (8611, 8612):
        with socket.socket() as s:
            print(f'  端口 {port}:', 'LISTEN' if s.connect_ex(('127.0.0.1', port)) == 0 else '空闲')
    return 0 if vite.exists() else 1


def service_present(port, kind):
    with socket.socket() as sock:
        if sock.connect_ex(('127.0.0.1', port)) != 0:
            return False
    endpoint = '/api/health' if kind == 'api' else '/__showcase_identity'
    try:
        with urlopen(f'http://127.0.0.1:{port}{endpoint}', timeout=2) as response:
            identity = json.load(response)
        if not isinstance(identity, dict):
            raise ValueError('服务身份格式无效')
        if identity.get('app') != ('showcase-ui01' if kind == 'api' else 'showcase-ui01-frontend'):
            raise ValueError('应用身份不匹配')
        workspace = identity.get('workspace_root')
        if not isinstance(workspace, str) or not workspace or Path(workspace).resolve() != ROOT.resolve():
            raise ValueError('源码根不匹配或缺少身份信息')
        if kind == 'api' and Path(identity.get('runtime_root', '')).resolve() != (ROOT/'runtime').resolve():
            raise ValueError('业务运行根不匹配')
    except (OSError, ValueError, TypeError) as error:
        raise SystemExit(f'端口{port}的服务归属校验失败：{error}。请检查对应服务。') from error
    return True


def wait_ready(children, timeout=READY_TIMEOUT):
    """等前端就绪再开浏览器；卡在依赖预构建时给明确提示，不自动删缓存或重启。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if any(p.poll() is not None for p in children):
            return 'exited'
        try:
            if service_present(API_PORT, 'api') and service_present(UI_PORT, 'ui'):
                with urlopen(f'http://127.0.0.1:{UI_PORT}/', timeout=1) as response:
                    if response.status == 200:
                        return 'ok'
        except (OSError, ValueError):
            pass
        time.sleep(.5)
    return 'timeout'


def main(*, open_browser=True):
    api_present = service_present(API_PORT, 'api')
    ui_present = service_present(UI_PORT, 'ui')
    url = f'http://127.0.0.1:{UI_PORT}/'
    if api_present and ui_present:
        if open_browser:
            webbrowser.open(url)
        return 0
    if not ui_present and not (ROOT / 'node_modules/vite').exists():
        raise SystemExit('请先在本目录运行 npm ci')
    node = resolve_node() if not ui_present else None
    env = {**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'}
    children = []
    try:
        if not api_present:
            children.append(subprocess.Popen([sys.executable, '-B', str(ROOT/'backend.py'),
                '--port', str(API_PORT), '--ui-port', str(UI_PORT)], cwd=ROOT, env=env))
        if not ui_present:
            print(f'启动 Vite · Node v{node["version"]} · {node["exe"]}')
            children.append(subprocess.Popen(
                [node['exe'], str(ROOT/'node_modules/vite/bin/vite.js'), '--host', '127.0.0.1',
                 '--port', str(UI_PORT), '--strictPort'], cwd=ROOT, env=env))
        state = wait_ready(children)
        if state == 'ok':
            if open_browser:
                webbrowser.open(url)
        elif state == 'timeout':
            print(f'服务在 {READY_TIMEOUT} 秒内未就绪，请检查本次启动日志。')
            return 1
        else:
            print('提示：子进程已退出，请查看上面的输出。')
            return 1
        print(f'LoadAgent独立工作台 {url} · 按 Ctrl+C 关闭本次补启动的服务。')
        while True:
            time.sleep(1)
            if any(p.poll() is not None for p in children):
                break
    except KeyboardInterrupt:
        pass
    finally:
        for p in children:
            if p.poll() is None:
                p.terminate()
                p.wait(timeout=10)
    return 0


if __name__ == '__main__':
    if '--check' in sys.argv:
        sys.exit(self_check())
    sys.exit(main(open_browser='--no-browser' not in sys.argv))
