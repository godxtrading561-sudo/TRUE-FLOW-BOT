name: True Flow Signal Bot

on:
  workflow_dispatch:
  schedule:
    - cron: "*/15 * * * *"

concurrency:
  group: true-flow-signal-bot
  cancel-in-progress: false

jobs:
  run-bot:
    runs-on: ubuntu-latest
    timeout-minutes: 360

    steps:
      - name: Checkout repository
        uses: actions/checkout@v4

      - name: Set up Python
        uses: actions/setup-python@v5
        with:
          python-version: "3.11"

      - name: Write requirements.txt
        shell: bash
        run: |
          cat <<'EOF' > requirements.txt
          python-telegram-bot>=21.0
          matplotlib>=3.8.0
          yfinance>=0.2.40
          tzdata>=2024.1
          EOF

      - name: Install dependencies
        shell: bash
        run: |
          python -m pip install --upgrade pip
          pip install -r requirements.txt

      - name: Fix line 623 indent if present
        shell: bash
        run: |
          python -c '
          p = "bot.py"
          lines = open(p, encoding="utf-8").readlines()
          if len(lines) >= 623 and "except asyncio.CancelledError:" in lines[622]:
              if len(lines) == 623 or not lines[623].strip():
                  lines.insert(623, "                break\n")
                  open(p, "w", encoding="utf-8").writelines(lines)
          '

      - name: Run Signal Bot
        env:
          BOT_TOKEN: ${{ secrets.BOT_TOKEN }}
          CHANNEL_ID: ${{ secrets.CHANNEL_ID }}
          ADMIN_USER_ID: ${{ secrets.ADMIN_USER_ID }}
        shell: bash
        run: |
          pwd
          ls -la
          tail -n 25 bot.py
          python -u bot.py
