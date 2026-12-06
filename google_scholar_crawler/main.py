"""Read public Scholar profile statistics without browser/proxy retry loops."""
import argparse
from datetime import datetime, timezone
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import time
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlparse
from urllib.request import Request, urlopen


class ProfileParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []
        self.name = ''
        self.metrics = []
        self.rows = []
        self.row = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = attrs.get('class', '').split()
        field = None
        if attrs.get('id') == 'gsc_prf_in':
            field = 'name'
        elif 'gsc_rsb_std' in classes:
            self.metrics.append('')
            field = 'metric'
        if tag == 'tr' and 'gsc_a_tr' in classes:
            self.row = {'title': '', 'citations': '', 'year': '', 'id': ''}
        if self.row is not None:
            if 'gsc_a_at' in classes:
                field = 'title'
                self.row['id'] = parse_qs(urlparse(attrs.get('href', '')).query).get('citation_for_view', [''])[0]
            elif 'gsc_a_ac' in classes:
                field = 'citations'
            elif 'gsc_a_h' in classes and tag == 'span':
                field = 'year'
        if tag not in {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'param', 'source', 'track', 'wbr'}:
            self.stack.append((tag, field))

    def handle_endtag(self, tag):
        if tag == 'tr' and self.row is not None:
            self.rows.append(self.row)
            self.row = None
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index][0] == tag:
                del self.stack[index:]
                break

    def handle_data(self, data):
        field = next((field for _, field in reversed(self.stack) if field), None)
        if field == 'name':
            self.name += data
        elif field == 'metric':
            self.metrics[-1] += data
        elif self.row is not None and field in self.row:
            self.row[field] += data


def number(text):
    cleaned = text.strip().replace(',', '').replace('\u00a0', '')
    if not re.fullmatch(r'\d+', cleaned):
        raise ValueError(f'Invalid citation metric: {text!r}')
    return int(cleaned)


def parse_profile(html, scholar_id):
    parser = ProfileParser()
    parser.feed(html)
    if not parser.name.strip() or len(parser.metrics) != 6:
        raise ValueError('Scholar profile statistics missing; possible consent/CAPTCHA/block page. Existing data will not be replaced.')
    if len(parser.rows) >= 100:
        raise ValueError('Profile needs publication pagination; refusing to publish a truncated list.')
    values = [number(value) for value in parser.metrics]
    publications = {}
    for row in parser.rows:
        if not row['id'].startswith(scholar_id + ':') or not row['title'].strip():
            raise ValueError('Unexpected publication identity in Scholar response.')
        publications[row['id']] = {
            'author_pub_id': row['id'],
            'bib': {'title': row['title'].strip(), 'pub_year': row['year'].strip()},
            'num_citations': number(row['citations']) if row['citations'].strip() else 0,
        }
    return dict(name=parser.name.strip(), scholar_id=scholar_id,
                citedby=values[0], citedby5y=values[1], hindex=values[2],
                hindex5y=values[3], i10index=values[4], i10index5y=values[5],
                publications=publications,
                updated=datetime.now(timezone.utc).isoformat())


def fetch_profile(scholar_id):
    url = 'https://scholar.google.com/citations?' + urlencode({'user': scholar_id, 'hl': 'en', 'pagesize': 100})
    for attempt in range(1, 4):
        print(f'Fetching public Scholar profile (attempt {attempt}/3, timeout 20s)', flush=True)
        try:
            request = Request(url, headers={'User-Agent': 'Mozilla/5.0', 'Accept-Language': 'en-US,en;q=0.9'})
            with urlopen(request, timeout=20) as response:
                return parse_profile(response.read().decode('utf-8'), scholar_id)
        except HTTPError as exc:
            if exc.code in (403, 429):
                raise RuntimeError(f'Google Scholar refused this runner (HTTP {exc.code}). Retry later or run locally; no data published.') from exc
            if attempt == 3:
                raise
            print(f'HTTP {exc.code}; retrying shortly.', flush=True)
        except (URLError, TimeoutError) as exc:
            if attempt == 3:
                raise
            print(f'Network failure: {exc}; retrying shortly.', flush=True)
        time.sleep(5)


def main():
    args = argparse.ArgumentParser()
    args.add_argument('--output-dir', type=Path, default=Path(__file__).parent / 'results')
    options = args.parse_args()
    scholar_id = os.environ.get('GOOGLE_SCHOLAR_ID', '').strip()
    if not re.fullmatch(r'[A-Za-z0-9_-]+', scholar_id):
        raise ValueError('GOOGLE_SCHOLAR_ID must be the profile ID, not a URL or an empty secret.')
    data = fetch_profile(scholar_id)
    options.output_dir.mkdir(parents=True, exist_ok=True)
    badge = {'schemaVersion': 1, 'label': 'citations', 'message': str(data['citedby'])}
    for filename, content in [('gs_data.json', data), ('gs_data_shieldsio.json', badge)]:
        (options.output_dir / filename).write_text(json.dumps(content, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(f"Updated {data['name']}: {data['citedby']} citations, {len(data['publications'])} publications", flush=True)


if __name__ == '__main__':
    main()
