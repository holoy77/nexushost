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

    print(f"[INFO] sing-box 已启动，本地 SOCKS5 端口: 127.0.0.1:{local_port}", flush=True)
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


def get_page_notifications(sb) -> list:
    try:
        texts = sb.execute_script(
            """
            const selectors = [
                '[role="alert"]',
                '[role="status"]',
                '[role="dialog"]',
                '[data-sonner-toast]',
                '[data-radix-toast-viewport] li',
                '.Toastify__toast',
                '[class*="toast" i]',
                '[class*="alert" i]'
            ];
            const results = new Set();
            for (const sel of selectors) {
                document.querySelectorAll(sel).forEach(el => {
                    const t = (el.innerText || '').trim();
                    if (t && t.length <= 300) {
                        results.add(t.replace(/\\s+/g, ' '));
                    }
                });
            }
            return Array.from(results);
            """
        )
        return texts or []
    except Exception:
        return []


def click_button_by_text(sb, xpath: str, text_match: str):
    try:
        sb.click(xpath, by="xpath")
    except Exception:
        clicked = sb.execute_script(
            f"""
            const btns = Array.from(document.querySelectorAll('button'));
            const target = btns.find(b => b.innerText && b.innerText.includes({json.dumps(text_match)}));
            if (target && !target.disabled) {{
                target.scrollIntoView({{block: 'center'}});
                target.click();
                return true;
            }}
            return false;
            """
        )
        if not clicked:
            raise RuntimeError(f"未能点击到 {text_match} 按钮")


def claim_daily_reward(sb):
    daily_xpath = '//button[contains(., "Resgatar Daily")]'
    try:
        if not sb.is_element_present(daily_xpath, by="xpath"):
            print("[INFO] 今日每日奖励已领取或暂不可领取，跳过。", flush=True)
            return

        before_diamonds = get_diamond_balance(sb)
        print("[INFO] 检测到每日奖励可领取，正在点击 Resgatar Daily...", flush=True)
        click_button_by_text(sb, daily_xpath, "Resgatar Daily")
        time.sleep(3)

        notices = get_page_notifications(sb)
        if notices:
            print(f"[INFO] 每日奖励页面提示: {' | '.join(notices)}", flush=True)

        after_diamonds = get_diamond_balance(sb)
        if after_diamonds <= before_diamonds:
            sb.refresh()
            time.sleep(3)
            after_diamonds = get_diamond_balance(sb)

        if after_diamonds > before_diamonds:
            gained = after_diamonds - before_diamonds
            print(f"[SUCCESS] 每日奖励领取成功！({before_diamonds} -> {after_diamonds}, +{gained})", flush=True)
        else:
            print(f"[WARN] 点击每日奖励后钻石未变化 (仍为 {after_diamonds})，继续执行看广告。", flush=True)
    except Exception as e:
        print(f"[WARN] 领取每日奖励时出现异常，继续执行看广告任务: {e}", flush=True)


def is_ad_playing(sb) -> bool:
    try:
        return bool(
            sb.execute_script(
                """
                const body = document.body ? document.body.innerText : '';
                return body.includes('Assistindo Anúncio') || body.includes('Anúncio Parceiro Nexus');
                """
            )
        )
    except Exception:
        return False


def login_and_open_coins(sb, email: str, password: str):
    print("[INFO] 正在访问登录页面...", flush=True)
    sb.uc_open_with_reconnect("https://nexushost.cloud/login", reconnect_time=4)
    sb.wait_for_element('input[type="password"]', timeout=20)

    sb.type('input[type="email"], input[name*="email" i]', email)
    sb.type('input[type="password"]', password)

    sb.click('//button[contains(., "Acessar Plataforma")]', by="xpath")
    print("[INFO] 已点击登录，等待跳转...", flush=True)

    for _ in range(20):
        if "/login" not in sb.get_current_url():
            break
        time.sleep(1)
    else:
        raise RuntimeError("登录超时或失败，仍停留在登录页面")

    print("[INFO] 登录成功，正在进入钻石任务页面...", flush=True)
    sb.open("https://nexushost.cloud/dashboard/coins")
    sb.wait_for_element('//button[contains(., "Assistir Anúncio")]', by="xpath", timeout=20)
    time.sleep(2)


def run_browser_session(email: str, password: str, local_proxy_port: int, start_round: int, total_rounds: int):
    chrome_args = ",".join([
        "--disable-dev-shm-usage",
        "--no-sandbox",
        "--disable-gpu",
        "--mute-audio",
    ])

    with SB(
        uc=True,
        xvfb=True,
        proxy=f"socks5://127.0.0.1:{local_proxy_port}",
        chromium_arg=chrome_args,
    ) as sb:
        login_and_open_coins(sb, email, password)
        current_diamonds = get_diamond_balance(sb)
        print(f"[INFO] 当前钻石数量: {current_diamonds}", flush=True)

        if start_round == 1:
            claim_daily_reward(sb)

        completed = start_round - 1
        btn_xpath = '//button[contains(., "Assistir Anúncio")]'

        for round_idx in range(start_round, total_rounds + 1):
            print(f"\n--- 第 {round_idx}/{total_rounds} 轮看广告 ---", flush=True)

            try:
                sb.wait_for_element(btn_xpath, by="xpath", timeout=15)
            except Exception:
                print("[WARN] 未找到看广告按钮（可能今日次数已达上限或处于冷却中），停止运行。", flush=True)
                return completed, True

            before_diamonds = get_diamond_balance(sb)
            click_button_by_text(sb, btn_xpath, "Assistir Anúncio")
            time.sleep(2)

            if is_ad_playing(sb):
                print(f"[INFO] 广告已开始播放，当前钻石: {before_diamonds}，等待剩余 20 秒...", flush=True)
                time.sleep(20)
            else:
                notices = get_page_notifications(sb)
                print(
                    f"[WARN] 点击后未检测到广告播放窗口，页面提示: {' | '.join(notices) if notices else '无'}",
                    flush=True,
                )
                time.sleep(20)

            after_diamonds = get_diamond_balance(sb)
            if after_diamonds <= before_diamonds:
                time.sleep(3)
                after_diamonds = get_diamond_balance(sb)

            if after_diamonds <= before_diamonds:
                notices = get_page_notifications(sb)
                if notices:
                    print(f"[INFO] 当前页面提示: {' | '.join(notices)}", flush=True)
                print("[INFO] 页面数值未自动刷新，尝试刷新页面验证...", flush=True)
                sb.refresh()
                try:
                    sb.wait_for_element(btn_xpath, by="xpath", timeout=15)
                except Exception:
                    pass
                time.sleep(2)
                after_diamonds = get_diamond_balance(sb)

            if after_diamonds > before_diamonds:
                gained = after_diamonds - before_diamonds
                completed = round_idx
                print(f"[SUCCESS] 钻石验证成功！({before_diamonds} -> {after_diamonds}, +{gained})", flush=True)
            else:
                print(f"[ERROR] 钻石未增加 (仍为 {after_diamonds})，终止后续轮次。", flush=True)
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
                print(f"[WARN] 浏览器会话异常中断 (第 {attempt}/{max_restarts} 次尝试): {e}", flush=True)
                if attempt == max_restarts:
                    raise
                time.sleep(3)

        print(f"\n[DONE] 任务结束，共成功完成 {completed}/{total_rounds} 轮。", flush=True)

    finally:
        if sb_proc and sb_proc.poll() is None:
            sb_proc.terminate()
            sb_proc.wait()


if __name__ == "__main__":
    main()
