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
            const kw = {json.dumps(text_match.lower())};
            const els = Array.from(document.querySelectorAll('button, a'));
            const target = els.find(el => el.innerText && el.innerText.toLowerCase().includes(kw));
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
        html = sb.get_page_source()
        match = re.search(r"(\d+h\s*\d*m?\s*restantes|\d+m\s*restantes|Expirado\s*restantes)", html, re.IGNORECASE)
        if match:
            return match.group(1)
    except Exception:
        pass
    return "未知"


def check_renew_success(sb, renew_xpath: str) -> bool:
    html = sb.get_page_source()
    if "Uptime Renovado" in html:
        print("[SUCCESS] 服务器续期成功！(检测到 Uptime Renovado 弹窗)", flush=True)
        close_announcement_modal(sb)
        return True

    try:
        after_btn = sb.find_element(renew_xpath, by="xpath")
        after_text = (after_btn.text or "").strip()
        after_disabled = is_button_disabled(after_btn)
        if after_disabled or "em " in after_text.lower():
            print(f"[SUCCESS] 按钮已进入冷却状态 ({after_text})，续期成功！", flush=True)
            return True
    except Exception:
        pass

    return False


def try_confirm_dialog(sb):
    confirm_xpaths = [
        '//button[contains(., "Confirmar")]',
        '//button[contains(., "Sim")]',
        '//button[contains(., "Continuar")]',
        '//*[@role="dialog"]//button[contains(., "Renovar")]',
    ]
    for cx in confirm_xpaths:
        try:
            if sb.is_element_visible(cx, by="xpath"):
                print("[INFO] 检测到二次确认弹窗，正在点击确认...", flush=True)
                sb.click(cx, by="xpath", timeout=10)
                time.sleep(3)
                return True
        except Exception:
            continue
    return False


def wait_for_login_form(sb, screenshot_name: str, timeout: int = 30):
    deadline = time.time() + timeout
    captcha_tried = False
    email_entry_clicks = 0

    email_entry_xpaths = [
        '//*[self::button or self::a][contains(translate(., "ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz"), "login com e-mail")]',
        '//*[self::button or self::a][contains(translate(., "ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz"), "entrar com e-mail")]',
        '//button[normalize-space()="Entrar"]',
    ]

    while time.time() < deadline:
        if sb.is_element_visible(PASSWORD_SELECTOR):
            return

        title = (sb.get_title() or "").lower()
        html = (sb.get_page_source() or "").lower()

        if not captcha_tried and ("just a moment" in title or "cf-turnstile" in html or "challenge-platform" in html):
            print("[INFO] 检测到 Cloudflare 验证，尝试自动过盾...", flush=True)
            captcha_tried = True
            try:
                sb.uc_gui_click_captcha()
            except Exception as e:
                print(f"[WARN] 过盾点击异常: {e}", flush=True)
            time.sleep(5)
            continue

        if email_entry_clicks < 2:
            for xpath in email_entry_xpaths:
                try:
                    if sb.is_element_visible(xpath, by="xpath") and not sb.is_element_visible(PASSWORD_SELECTOR):
                        print("[INFO] 检测到邮箱登录入口，正在点击展开...", flush=True)
                        click_button_by_text(sb, xpath, "login com e-mail")
                        email_entry_clicks += 1
                        time.sleep(2)
                        break
                except Exception:
                    continue

        time.sleep(1)

    cur_url = sb.get_current_url()
    cur_title = sb.get_title()
    body_text = ""
    try:
        body_text = (sb.get_text("body") or "").strip().replace("\n", " ")[:400]
    except Exception:
        pass

    sb.save_screenshot(screenshot_name)
    print(f"[DEBUG] 登录页加载超时 | URL: {cur_url} | Title: {cur_title}", flush=True)
    print(f"[DEBUG] 页面内容片段: {body_text}", flush=True)
    raise RuntimeError(f"未能找到密码输入框，已保存截图 {screenshot_name}")


def login_and_open_bot(sb, email: str, password: str):
    sb.set_window_size(1920, 1080)
    print("[INFO] 正在访问登录页面...", flush=True)
    sb.uc_open_with_reconnect("https://nexushost.cloud/login", reconnect_time=5)
    wait_for_login_form(sb, "debug_renew_login_fail.png", timeout=30)

    sb.type(EMAIL_SELECTOR, email)
    sb.type(PASSWORD_SELECTOR, password)

    submit_xpath = '//button[@type="submit" or contains(., "Acessar Plataforma") or contains(., "Entrar") or contains(., "Fazer login")]'
    click_button_by_text(sb, submit_xpath, "entrar")
    print("[INFO] 已点击登录，等待跳转...", flush=True)

    for _ in range(25):
        if "/login" not in sb.get_current_url():
            break
        time.sleep(1)
    else:
        sb.save_screenshot("debug_renew_login_timeout.png")
        raise RuntimeError("登录超时或失败，仍停留在登录页面")

    print(f"[INFO] 登录成功，正在进入服务器续期页面: {BOT_URL}", flush=True)
    sb.open(BOT_URL)
    try:
        sb.wait_for_element('//button[contains(., "Renovar")]', by="xpath", timeout=25)
    except Exception:
        sb.save_screenshot("debug_renew_bot_page.png")
        print(f"[DEBUG] 服务器页未找到 Renovar 按钮 | URL: {sb.get_current_url()} | Title: {sb.get_title()}", flush=True)
        raise
    time.sleep(2)
    close_announcement_modal(sb)


def run_renew_session(email: str, password: str, local_proxy_port: int):
    chrome_args = ",".join([
        "--disable-dev-shm-usage",
        "--no-sandbox",
        "--disable-gpu",
        "--mute-audio",
        "--window-size=1920,1080",
    ])

    with SB(
        uc=True,
        xvfb=True,
        proxy=f"socks5://127.0.0.1:{local_proxy_port}",
        chromium_arg=chrome_args,
    ) as sb:
        login_and_open_bot(sb, email, password)
        print(f"[INFO] 当前剩余时间: {get_remaining_time_text(sb)}", flush=True)

        renew_xpath = '//button[contains(., "Renovar")]'
        btn = sb.find_element(renew_xpath, by="xpath")
        btn_text = (btn.text or "").strip()
        is_disabled = is_button_disabled(btn)

        print(f"[INFO] 检测到续期按钮: {btn_text} (disabled={is_disabled})", flush=True)

        if is_disabled or "em " in btn_text.lower():
            print(f"[INFO] 当前尚在冷却期内 ({btn_text})，跳过本次续期。", flush=True)
            return

        print("[INFO] 续期按钮可用，正在点击 Renovar...", flush=True)
        close_announcement_modal(sb)
        click_button_by_text(sb, renew_xpath, "Renovar")
        time.sleep(3)
        try_confirm_dialog(sb)

        if check_renew_success(sb, renew_xpath):
            print(f"[INFO] 续期后剩余时间: {get_remaining_time_text(sb)}", flush=True)
            return

        print("[WARN] 首次点击未检测到续期生效，尝试 JS 补点一次...", flush=True)
        js_click_button_by_text(sb, "Renovar")
        time.sleep(3)
        try_confirm_dialog(sb)

        if check_renew_success(sb, renew_xpath):
            print(f"[INFO] 续期后剩余时间: {get_remaining_time_text(sb)}", flush=True)
            return

        print("[INFO] 刷新页面进行最终校验...", flush=True)
        sb.refresh()
        time.sleep(3)
        close_announcement_modal(sb)

        if check_renew_success(sb, renew_xpath):
            print(f"[INFO] 续期后剩余时间: {get_remaining_time_text(sb)}", flush=True)
            return

        sb.save_screenshot("debug_renew_fail.png")
        raise RuntimeError("点击续期后未检测到成功提示，请查看 debug_renew_fail.png 截图")


def main():
    email = os.environ.get("NEXUS_EMAIL", "").strip()
    password = os.environ.get("NEXUS_PASSWORD", "").strip()
    hy2_uri = os.environ.get("HY2_URI", "").strip()

    if not email or not password or not hy2_uri:
        raise ValueError("请设置环境变量: NEXUS_EMAIL, NEXUS_PASSWORD, HY2_URI")

    local_proxy_port = 10808
    sb_proc = parse_hy2_and_start_singbox(hy2_uri, local_proxy_port)

    max_retries = 2
    try:
        for attempt in range(1, max_retries + 1):
            try:
                run_renew_session(email, password, local_proxy_port)
                break
            except Exception as e:
                print(f"[WARN] 续期执行异常 (第 {attempt}/{max_retries} 次尝试): {e}", flush=True)
                if attempt == max_retries:
                    raise
                time.sleep(3)
    finally:
        if sb_proc and sb_proc.poll() is None:
            sb_proc.terminate()
            sb_proc.wait()


if __name__ == "__main__":
    main()
