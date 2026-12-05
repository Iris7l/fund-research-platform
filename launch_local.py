"""Portable local launcher. Run using the system Python (3.10+)."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import secrets
import signal
import socket
import subprocess
import sys
import time
import urllib.request
import venv
import webbrowser

ROOT = Path(__file__).resolve().parent
ENV = ROOT / '.venv'
PY = ENV / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
MARK = ENV / '.drc-local-environment.json'
REQ = ROOT / 'requirements.txt'
HOST = '127.0.0.1'


def say(message):
    print(message, flush=True)


def identity():
    return {'project': str(ROOT), 'python': str(Path(sys.executable).resolve()),
            'version': list(sys.version_info[:3]), 'platform': sys.platform}


def env_ok():
    try:
        state = json.loads(MARK.read_text(encoding='utf-8'))
        if state.get('identity') != identity():
            return False
        return subprocess.run([str(PY), '-c',
            'import pathlib,sys,pip; assert pathlib.Path(sys.prefix).resolve() == pathlib.Path(sys.argv[1]).resolve()',
            str(ENV)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
    except (OSError, ValueError):
        return False


def prepare():
    say('[1/3] 检查本机 Python 虚拟环境...')
    if not env_ok():
        if ENV.is_symlink() or (ENV.exists() and not ENV.is_dir()):
            ENV.unlink()
        elif ENV.exists():
            say('检测到旧环境或失效环境，正在重建...')
            shutil.rmtree(ENV)
        venv.EnvBuilder(with_pip=True).create(ENV)
        MARK.write_text(json.dumps({'identity': identity()}), encoding='utf-8')
    say('[2/3] 检查并安装依赖...')
    digest = hashlib.sha256(REQ.read_bytes()).hexdigest()
    state = json.loads(MARK.read_text(encoding='utf-8'))
    imports = subprocess.run([str(PY), '-c', 'import fastapi,uvicorn,pydantic,openpyxl,httpx,pymupdf,bs4'],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if state.get('requirements') != digest or imports.returncode:
        cmd = [str(PY), '-m', 'pip', 'install', '-r', str(REQ), '--disable-pip-version-check']
        result = subprocess.run(cmd)
        if result.returncode:
            subprocess.run(cmd + ['-i', 'https://pypi.tuna.tsinghua.edu.cn/simple'], check=True)
        subprocess.run([str(PY), '-c', 'import fastapi,uvicorn,pydantic,openpyxl,httpx,pymupdf,bs4'], check=True)
        state['requirements'] = digest
        MARK.write_text(json.dumps(state), encoding='utf-8')


def choose_port(preferred):
    for port in range(preferred, min(preferred + 100, 65536)):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            if os.name == 'nt' and hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            try:
                sock.bind((HOST, port))
                return port
            except OSError:
                continue
    raise RuntimeError('未找到可用端口，请通过 PORT 指定其他端口。')


def main():
    if sys.version_info < (3, 10):
        raise RuntimeError('请先安装 Python 3.10 或更高版本。')
    os.chdir(ROOT)
    prepare()
    preferred = int(os.environ.get('PORT', '8080'))
    if not 1 <= preferred <= 65535:
        raise ValueError('PORT 必须为 1 到 65535 的整数。')
    port = choose_port(preferred)
    if port != preferred:
        say(f'端口 {preferred} 已占用，自动改用 {port}，不关闭其他程序。')
    url = f'http://{HOST}:{port}'
    say('[3/3] 正在启动后端并等待真实就绪...')
    launch_id = secrets.token_hex(12)
    env = dict(os.environ, PORT=str(port), DRC_LAUNCH_ID=launch_id)
    proc = subprocess.Popen([str(PY), '-m', 'uvicorn', 'app.main:app', '--host', HOST, '--port', str(port)], cwd=ROOT, env=env)
    def stop_service(signum, frame):
        raise KeyboardInterrupt

    previous_handlers = {}
    try:
        for sig in (signal.SIGTERM, getattr(signal, 'SIGHUP', None)):
            if sig is not None:
                previous_handlers[sig] = signal.signal(sig, stop_service)
        deadline = time.monotonic() + 60
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                raise RuntimeError(f'后端启动失败（退出码 {proc.returncode}），未自动打开网页。')
            try:
                with opener.open(url + '/openapi.json', timeout=1) as response:
                    info = json.load(response).get('info', {})
                    confirmed = response.headers.get('X-DRC-Launch-ID') == launch_id
                if confirmed and info.get('version') in ('3.0.0', '4.0.0') and proc.poll() is None:
                    time.sleep(0.3)
                    if proc.poll() is None:
                        break
            except (OSError, ValueError):
                pass
            time.sleep(0.25)
        else:
            raise RuntimeError('后端未在规定时间内就绪，未自动打开网页。')
        browser_url = f'{url}/?launch={launch_id}'
        say(f'当前项目目录：{ROOT}')
        say(f'启动成功！请打开 {browser_url} （Ctrl+C 停止服务）')
        if os.environ.get('DRC_NO_BROWSER') != '1':
            try:
                webbrowser.open(browser_url)
            except Exception:
                pass
        return proc.wait()
    except KeyboardInterrupt:
        return 0
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        for sig, handler in previous_handlers.items():
            signal.signal(sig, handler)


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as exc:
        say(f'[错误] {exc}')
        sys.exit(1)
