name: Video Fetcher

on:
  workflow_dispatch:
    inputs:
      target_url:
        description: 'כתובת האתר לסריקה'
        required: true
        type: string

jobs:
  fetch:
    runs-on: ubuntu-latest
    steps:
      - name: Checkout repository
        uses: actions/checkout@v4

      - name: Set up Python
        uses: actions/setup-python@v5
        with:
          python-version: '3.12'

      - name: Install dependencies
        run: |
          pip install requests beautifulsoup4 playwright
          playwright install chromium

      - name: Run scraper
        env:
          TARGET_URL: ${{ github.event.inputs.target_url }}
        run: python scraper.py

      - name: Upload result
        if: always()
        uses: actions/upload-artifact@v4
        with:
          name: package-download
          path: output_bundle.exe
          if-no-files-found: warn
