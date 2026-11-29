import json
import os
import re
import subprocess
import time
import urllib.parse
from seleniumbase import SB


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

    print(f"[INFO] sing-box 已启动，本地 SOCKS5 端口: 127.0.0.1:{local_port}")
    return proc


def get_diamond_balance(sb) -> int:
    selectors = [
        '//*[contains(text(), "Saldo:")]',
        '//*[contains(text(), "Saldo")]/..',
    ]
    for xpath in selectors:
        try:
            elements = sb.find_elements(xpath, by="xpath")
            for el in elements:
                text = el.text.strip()
                match = re.search(r"Saldo:\s*(\d+)", text)
                if match:
                    return int(match.group(1))
        except Exception:
            continue

    html = sb.get_page_source()
    match = re.search(r"Saldo:\s*(?:<[^>]+>\s*)*(\d+)", html)
    if match:
        return int(match.group(1))

    raise RuntimeError("未能读取到右上角钻石数量")


def login_and_open_coins(sb, email: str, password: str):
    print("[INFO] 正在访问登录页面...")
    sb.uc_open_with_reconnect("https://nexushost.cloud/login", reconnect_time=4)
    sb.wait_for_element('input[type="password"]', timeout=20)

    sb.type('input[type="email"], input[name*="email" i]', email)
    sb.type('input[type="password"]', password)

    sb.click('//button[contains(., "Acessar Plataforma")]', by="xpath")
    print("[INFO] 已点击登录，等待跳转...")

    for _ in range(20):
        if "/login" not in sb.get_current_url():
            break
        time.sleep(1)
    else:
        raise RuntimeError("登录超时或失败，仍停留在登录页面")

    print("[INFO] 登录成功，正在进入钻石任务页面...")
    sb.open("https://nexushost.cloud/dashboard/coins")
    sb.wait_for_element('//button[contains(., "Assistir Anúncio")]', by="xpath", timeout=20)
    time.sleep(2)


def run_browser_session(email: str, password: str, local_proxy_port: int, start_round: int, total_rounds: int):
    chrome_args = ",".join([
        "--disable-dev-shm-usage",
        "--no-sandbox",
        "--disable-gpu",
        "--disable-software-rasterizer",
        "--mute-audio",
        "--disable-extensions",
        "--js-flags=--max-old-space-size=512",
    ])

    with SB(
        uc=True,
        headless=True,
        xvfb=True,
        proxy=f"socks5://127.0.0.1:{local_proxy_port}",
        chromium_arg=chrome_args,
        page_load_strategy="eager",
    ) as sb:
        login_and_open_coins(sb, email, password)
        current_diamonds = get_diamond_balance(sb)
        print(f"[INFO] 当前钻石数量: {current_diamonds}")

        completed = start_round - 1
        btn_xpath = '//button[contains(., "Assistir Anúncio")]'

        for round_idx in range(start_round, total_rounds + 1):
            print(f"\n--- 第 {round_idx}/{total_rounds} 轮看广告 ---")

            try:
                sb.wait_for_element(btn_xpath, by="xpath", timeout=15)
            except Exception:
                print("[WARN] 未找到看广告按钮（可能今日次数已达上限或处于冷却中），停止运行。")
                return completed, True

            main_window = sb.driver.current_window_handle
            before_diamonds = get_diamond_balance(sb)

            # 使用 JS 触发点击，避免遮罩层拦截或同步阻塞
            btn = sb.find_element(btn_xpath, by="xpath")
            sb.execute_script("arguments[0].click();", btn)
            print(f"[INFO] 已点击看广告按钮，当前钻石: {before_diamonds}，等待 21 秒...")

            # 分段等待并及时清理弹出的重负载广告窗口，防止内存占用过高崩溃
            for sec in range(21):
                time.sleep(1)
                if sec in (3, 10, 20):
                    try:
                        handles = sb.driver.window_handles
                        if len(handles) > 1:
                            for h in handles:
                                if h != main_window:
                                    sb.driver.switch_to.window(h)
                                    sb.driver.close()
                            sb.driver.switch_to.window(main_window)
                    except Exception:
                        pass

            after_diamonds = get_diamond_balance(sb)
            if after_diamonds <= before_diamonds:
                time.sleep(3)
                after_diamonds = get_diamond_balance(sb)

            if after_diamonds <= before_diamonds:
                print("[INFO] 页面数值未自动刷新，尝试刷新页面验证...")
                sb.refresh()
                sb.wait_for_element(btn_xpath, by="xpath", timeout=15)
                time.sleep(2)
                after_diamonds = get_diamond_balance(sb)

            if after_diamonds > before_diamonds:
                gained = after_diamonds - before_diamonds
                completed = round_idx
                print(f"[SUCCESS] 钻石验证成功！({before_diamonds} -> {after_diamonds}, +{gained})")
            else:
                print(f"[ERROR] 钻石未增加 (仍为 {after_diamonds})，终止后续轮次。")
                return completed, True

            time.sleep(2)

        return completed, True


def main():
    email = os.environ.get("NEXUS_EMAIL", "").strip()
    password = os.environ.get("NEXUS_PASSWORD", "").strip()
    hy2_uri = os.environ.get("HY2_URI", "").strip()

    if not email or not password or not hy2_uri:
        raise ValueError("请设置环境变量: NEXUS_EMAIL, NEXUS_PASSWORD, HY2_URI")

    local_proxy_port = 10808
    sb_proc = parse_hy2_and_start_singbox(hy2_uri, local_proxy_port)

    total_rounds = 20
    completed = 0
    max_restarts = 3

    try:
        for attempt in range(1, max_restarts + 1):
            try:
                completed, finished = run_browser_session(
                    email=email,
                    password=password,
                    local_proxy_port=local_proxy_port,
                    start_round=completed + 1,
                    total_rounds=total_rounds,
                )
                if finished:
                    break
            except Exception as e:
                print(f"[WARN] 浏览器会话异常中断 (第 {attempt}/{max_restarts} 次尝试): {e}")
                if attempt == max_restarts:
                    raise
                time.sleep(3)

        print(f"\n[DONE] 任务结束，共成功完成 {completed}/{total_rounds} 轮。")

    finally:
        if sb_proc and sb_proc.poll() is None:
            sb_proc.terminate()
            sb_proc.wait()


if __name__ == "__main__":
    main()
