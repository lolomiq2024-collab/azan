name: Sync Episodes (extractor-player)

on:
  schedule:
    - cron: "0 */6 * * *"
  workflow_dispatch:

permissions:
  contents: write

jobs:
  sync:
    runs-on: ubuntu-latest
    steps:
      - name: Checkout branch
        uses: actions/checkout@v4
        with:
          ref: extractor-player
          fetch-depth: 0

      - name: Set up Python
        uses: actions/setup-python@v5
        with:
          python-version: "3.12"
          cache: "pip"

      - name: Install dependencies
        run: pip install -r requirements.txt

      - name: Install Playwright Browsers
        run: playwright install chromium --with-deps

      - name: Run episode sync
        run: python scripts/sync_episodes.py

      - name: Commit and push series_list.json
        run: |
          git config user.name "github-actions[bot]"
          git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
          git add channels/series_list.json
          if git diff --staged --quiet; then
            echo "No changes to series_list.json."
          else
            git commit -m "chore: sync new episodes in series_list.json"
            git pull --rebase origin extractor-player
            git push origin extractor-player
          fi
