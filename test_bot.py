"""
本地交互聊天：调用与 Dashboard 相同的 POST /api/chat（需先启动 main.py）。

用法:
  python test_bot.py
  python test_bot.py http://127.0.0.1:8081

服务端若使用非默认配置，请先例如: python main.py -c config.dev.yaml
"""
import json
import sys
import io

import requests

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
sys.stdin = io.TextIOWrapper(sys.stdin.buffer, encoding='utf-8')

BASE_URL = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8081"
CHAT_URL = f"{BASE_URL.rstrip('/')}/api/chat"


def main():
    print("本地聊天测试（走 /api/chat，与网页一致）")
    print(f"服务地址: {CHAT_URL}")
    print("输入消息后回车发送；输入 quit / exit / 退出 结束。\n")

    messages = []

    while True:
        try:
            text = input("你: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\n再见。")
            break

        if not text:
            continue
        if text.lower() in ("quit", "exit", "q", "退出"):
            print("再见。")
            break

        messages.append({"role": "user", "content": text})

        try:
            r = requests.post(
                CHAT_URL,
                json={"messages": messages},
                headers={"Content-Type": "application/json"},
                timeout=180,
            )
        except requests.RequestException as e:
            print(f"请求失败: {e}\n请先在本机运行: python main.py")
            messages.pop()
            continue

        try:
            data = r.json()
        except json.JSONDecodeError:
            print(f"非 JSON 响应 ({r.status_code}): {r.text[:500]}")
            messages.pop()
            continue

        if not r.ok:
            print(f"错误 本服务 HTTP {r.status_code}，上游: {data.get('upstream_status')}")
            print(data.get("content", data))
            messages.pop()
            continue

        reply = data.get("content", str(data))
        print(f"AI: {reply}\n")
        messages.append({"role": "assistant", "content": reply})


if __name__ == "__main__":
    main()
