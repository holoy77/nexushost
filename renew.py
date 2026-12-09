import json
import os
import re
import subprocess
import time
import urllib.parse
from seleniumbase import SB


BOT_URL = os.environ.get(
    "NEXUS_BOT_URL",
    "https://nexushost.cloud/dashboard/bots/96748508-d68e-4284-8782-ef30d1ff2c3e",
).strip()

PASSWORD_SELECTOR = 'input[type="password"], input[name*="pass" i], input[name*="senha" i]'
EMAIL_SELECTOR = 'input[type="email"], input[name*="email" i], input[placeholder*="mail" i]'


def parse_hy2_and_start_singbox(hy2_uri: str, local_port: int = 10808):
    parsed = urllib.parse.urlparse(hy2_uri.strip())
    if parsed.scheme not in ("hysteria2", "hy2"):
        raise ValueError("无效的 Hysteria2 链接，必须以 hysteria2:// 或 hy2:// 开头")

    password = urllib.parse.unquote(parsed.username or "")
    server = parsed.hostname
    port = parsed.port or 443
    params = urllib.parse.parse_qs(parsed.query)

    sni = params.get("sni", [server])[0]
    insecure = params.get("insecure", ["0"])[0] in ("1", "true", "True")
    obfs_type = params.get("obfs", [None])[0]
    obfs_password = params.get("obfs-password", [None])[0]

    outbound = {
        "type": "hysteria2",
        "tag": "proxy",
        "server": server,
        "server_port": port,
        "password": password,
        "tls": {
            "enabled": True,
            "server_name": sni,
            "insecure": insecure,
        },
    }

    if obfs_type and obfs_password:
        outbound["obfs"] = {
            "type": obfs_type,
            "password": obfs_password,
        }

    config = {
        "log": {"level": "warn"},
        "inbounds": [
            {
                "type": "socks",
                "tag": "socks-in",
                "listen": "127.0.0.1",
                "listen_port": local_port,
            }
        ],
        "outbounds": [
            outbound,
            {"type": "direct", "tag": "direct"},
        ],
    }

    with open("singbox_config.json", "w", encoding="utf-8") as f:
        json.dump(config, f, indent=2)

    proc = subprocess.Popen(
        ["sing-box", "run", "-c", "singbox_config.json"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    time.sleep(3)
    if proc.poll() is not None:
        err = proc.stderr.read().decode("utf-8", errors="ignore")
        raise RuntimeError(f"sing-box 启动失败: {err}")

    print(f"[INFO] sing-box 已启动，本地 SOCKS5 端口: 127.0.0.1:{local_port}", flush=True)

    try:
        res = subprocess.run(
            ["curl", "-fsSL", "-x", f"socks5h://127.0.0.1:{local_port}", "-m", "10", "https://api.ipify.org"],
            capture_output=True,
            text=True,
        )
        if res.returncode == 0 and res.stdout.strip():
            print(f"[INFO] 代理连通性正常，出口 IP: {res.stdout.strip()}", flush=True)
        else:
            print(f"[WARN] 代理连通性测试失败: {res.stderr.strip()}", flush=True)
    except Exception as e:
        print(f"[WARN] 代理检测异常: {e}", flush=True)

    return proc


def is_button_disabled(btn) -> bool:
    try:
        disabled_attr = btn.get_attribute("disabled")
        if disabled_attr is not None and str(disabled_attr).lower() != "false":
            return True
    except Exception:
        pass

    try:
        aria_disabled = btn.get_attribute("aria-disabled")
        if aria_disabled is not None and str(aria_disabled).lower() == "true":
            return True
    except Exception:
        pass

    try:
        fn = getattr(btn, "is_enabled", None)
        if callable(fn):
            return not fn()
    except Exception:
        pass

    return False


def js_click_button_by_text(sb, text_match: str):
    sb.execute_script(
        f"""
        (() => {{
            const btns = Array.from(document.querySelectorAll('button'));
            const target = btns.find(b => b.innerText && b.innerText.includes({json.dumps(text_match)}));
            if (target && !target.disabled) {{
                target.scrollIntoView({{block: 'center'}});
                target.click();
            }}
        }})();
        """
    )


def click_button_by_text(sb, xpath: str, text_match: str):
    try:
        sb.click(xpath, by="xpath", timeout=10)
        return
    except Exception:
        pass
    js_click_button_by_text(sb, text_match)


def close_announcement_modal(sb):
    modal_btn_xpath = '//button[contains(., "Entendido")]'
    for _ in range(3):
        try:
            if sb.is_element_visible(modal_btn_xpath, by="xpath"):
                print("[INFO] 检测到弹窗，正在点击 Entendido 关闭...", flush=True)
                click_button_by_text(sb, modal_btn_xpath, "Entendido")
                time.sleep(1.5)
            else:
                break
        except Exception:
            break


def get_remaining_time_text(sb) -> str:
    try:
        html = sb.
