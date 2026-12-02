"""Exercise both source candidates through their actual build entry point."""
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from html.parser import HTMLParser
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1]
PROPERTIES = (('quadrant-resourcing', 'quadrantresourcing.com', 'www.quadrantresourcing.com'),)


class Metadata(HTMLParser):
    def __init__(self, text):
        super().__init__()
        self.canonical = []
        self.og_url = []
        self.json_data = []
        self.in_json = False
        self.json_text = ''
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'link' and 'canonical' in attrs.get('rel', '').lower().split():
            self.canonical.append(attrs['href'])
        if tag == 'meta' and attrs.get('property', '').lower() == 'og:url':
            self.og_url.append(attrs['content'])
        if tag == 'script':
            self.in_json = attrs.get('type', '').lower() == 'application/ld+json'
            self.json_text = ''

    def handle_data(self, data):
        if self.in_json:
            self.json_text += data

    def handle_endtag(self, tag):
        if tag == 'script' and self.in_json:
            self.json_data.append(json.loads(self.json_text))
            self.in_json = False


def snapshot(root):
    return {path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in root.rglob('*') if path.is_file()}


class BuildTests(unittest.TestCase):
    def fixture(self, repo):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        project = Path(temp.name)
        shutil.copytree(ROOT / 'scripts', project / 'scripts',
                        ignore=shutil.ignore_patterns('__pycache__'))
        (project / 'dist').mkdir()
        return project

    def build(self, project, base=''):
        return subprocess.run([sys.executable, 'scripts/prepare-pages.py', '--base-path', base],
                              cwd=project, text=True, capture_output=True)

    def test_scoped_metadata_changes_preserve_body_assets_sources_and_cname(self):
        for repo, old, new in PROPERTIES:
            with self.subTest(repo=repo):
                project = self.fixture(repo)
                dist = project / 'dist'
                data = {'@context': 'https://schema.org', '@type': 'WebPage',
                        'url': f'https://{old}/section/?x=1&y=2#part',
                        '@id': f'https://{old}/#page',
                        'description': f'Read https://{old}/ without changing this prose.',
                        'isPartOf': {'@type': 'WebSite', 'url': f'https://{old}/'},
                        'sameAs': [f'https://{old}/about/', 'https://external.example/'],
                        'image': {'url': f'https://{old}/asset.png'},
                        'contactPoint': {'email': f'mailto:editor@{old}'}}
                body = f'<body><p>Keep https://{old}/ in visible copy.</p><a href="https://{old}/legacy/">Original link</a><a href="mailto:editor@{old}">Email</a><a href="/contact/">Contact</a></body>'
                inert = f'<!-- <link rel="canonical" href="https://{old}/comment/"> --><script>const sample = \'<meta property="og:url" content="https://{old}/code/">\';</script>'
                html = f'<!doctype html><html><head>{inert}<LINK HREF=\'https://{old}/section/?x=1&amp;y=2#part\' REL="alternate canonical"><meta content="https://{old}/section/?x=1&amp;y=2#part" property="og:url"><script type="application/ld+json">{json.dumps(data)}</script><link rel="alternate" href="https://{old}/feed.xml"><meta property="og:image" content="https://{old}/image.png"></head>{body}</html>'
                (dist / 'index.html').write_text(html, encoding='utf-8')
                (dist / 'CNAME').write_text(old + '\n', encoding='ascii')
                (dist / 'asset.bin').write_bytes(bytes(range(256)))
                (dist / 'robots.txt').write_text(f'User-agent: *\nAllow: /\n# Keep https://{old}/history/\nSitemap: https://{old}/sitemap.xml\n', encoding='utf-8')
                (dist / 'sitemap.xml').write_text(f'<?xml version="1.0"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><url><loc>https://{old}/section/?x=1&amp;y=2#part</loc></url><url><loc>https://external.example/</loc></url></urlset>', encoding='utf-8')
                before = snapshot(dist)
                result = self.build(project)
                self.assertEqual(result.returncode, 0, result.stderr)
                site = project / '_site'
                output = (site / 'index.html').read_text(encoding='utf-8')
                meta = Metadata(output)
                self.assertEqual(meta.canonical, [f'https://{new}/section/?x=1&y=2#part'])
                self.assertEqual(meta.og_url, [f'https://{new}/section/?x=1&y=2#part'])
                structured = meta.json_data[0]
                self.assertEqual(structured['url'], f'https://{new}/section/?x=1&y=2#part')
                self.assertEqual(structured['@id'], f'https://{new}/#page')
                self.assertEqual(structured['isPartOf']['url'], f'https://{new}/')
                self.assertEqual(structured['image']['url'], f'https://{new}/asset.png')
                self.assertEqual(structured['sameAs'], [f'https://{new}/about/', 'https://external.example/'])
                self.assertEqual(structured['description'], data['description'])
                self.assertEqual(structured['contactPoint'], data['contactPoint'])
                self.assertEqual(output.split('<body>', 1)[1], html.split('<body>', 1)[1])
                self.assertIn(inert, output)
                self.assertIn(f'<link rel="alternate" href="https://{old}/feed.xml">', output)
                self.assertIn(f'<meta property="og:image" content="https://{old}/image.png">', output)
                self.assertEqual((site / 'CNAME').read_bytes(), (dist / 'CNAME').read_bytes())
                self.assertEqual((site / 'asset.bin').read_bytes(), bytes(range(256)))
                self.assertTrue((site / '.nojekyll').exists())
                self.assertEqual(snapshot(dist), before)
                robots = (site / 'robots.txt').read_text(encoding='utf-8')
                self.assertIn(f'Sitemap: https://{new}/sitemap.xml', robots)
                self.assertIn(f'# Keep https://{old}/history/', robots)
                locations = [node.text for node in ElementTree.fromstring((site / 'sitemap.xml').read_text()).iter() if node.tag.endswith('}loc')]
                self.assertEqual(locations, [f'https://{new}/section/?x=1&y=2#part', 'https://external.example/'])

    def test_real_homepages_keep_all_body_content(self):
        for repo, old, new in PROPERTIES:
            with self.subTest(repo=repo):
                project = self.fixture(repo)
                original = (ROOT / 'dist/index.html').read_text(encoding='utf-8')
                (project / 'dist/index.html').write_text(original, encoding='utf-8')
                result = self.build(project)
                self.assertEqual(result.returncode, 0, result.stderr)
                output = (project / '_site/index.html').read_text(encoding='utf-8')
                metadata = Metadata(output)
                self.assertEqual(metadata.canonical, [f'https://{new}/'])
                self.assertEqual(metadata.og_url, [f'https://{new}/'])
                self.assertEqual(metadata.json_data[0]['url'], f'https://{new}/')
                self.assertEqual(metadata.json_data[0]['isPartOf']['url'], f'https://{new}/')
                self.assertEqual(output.split('<body>', 1)[1], original.split('<body>', 1)[1])

    def test_preview_base_path_leaves_canonical_absolute(self):
        for repo, old, new in PROPERTIES:
            with self.subTest(repo=repo):
                project = self.fixture(repo)
                html = f'<link rel="canonical" href="https://{old}/child/"><a href="/contact/">Contact</a>'
                (project / 'dist/index.html').write_text(html, encoding='utf-8')
                result = self.build(project, '/preview')
                self.assertEqual(result.returncode, 0, result.stderr)
                output = (project / '_site/index.html').read_text(encoding='utf-8')
                self.assertEqual(Metadata(output).canonical, [f'https://{new}/child/'])
                self.assertIn('href="/preview/contact/"', output)

    def test_idempotence_and_exact_origin_matching(self):
        for repo, old, new in PROPERTIES:
            with self.subTest(repo=repo):
                project = self.fixture(repo)
                urls = [f'https://{old}.evil.example/x', f'https://user@{old}/x',
                        f'https://other.example/{old}/', f'https://{new}/already/']
                (project / 'dist/index.html').write_text(''.join(f'<link rel="canonical" href="{url}">' for url in urls), encoding='utf-8')
                result = self.build(project)
                self.assertEqual(result.returncode, 0, result.stderr)
                site = project / '_site'
                self.assertEqual(Metadata((site / 'index.html').read_text()).canonical, urls)
                spec = importlib.util.spec_from_file_location('candidate_' + repo.replace('-', '_'),
                                                              ROOT / 'scripts/canonical_metadata.py')
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                before = snapshot(site)
                module.normalise_tree(site)
                self.assertEqual(snapshot(site), before)

    def test_json_ld_serialisation_retains_script_boundaries(self):
        for repo, old, new in PROPERTIES:
            with self.subTest(repo=repo):
                project = self.fixture(repo)
                data = {'url': f'https://{old}/',
                        'description': '</script><img id="injected" src=x>&'}
                encoded = json.dumps(data).replace('<', r'\u003c').replace('>', r'\u003e').replace('&', r'\u0026')
                (project / 'dist/index.html').write_text('<script type="application/ld+json">' + encoded + '</script>', encoding='utf-8')
                result = self.build(project)
                self.assertEqual(result.returncode, 0, result.stderr)
                output = (project / '_site/index.html').read_text(encoding='utf-8')
                self.assertEqual(output.lower().count('<script'), 1)
                self.assertEqual(output.lower().count('</script>'), 1)
                self.assertNotIn('<img', output.lower())
                self.assertIn(r'\u003c', output)
                self.assertIn(r'\u003e', output)
                self.assertIn(r'\u0026', output)
                parsed = Metadata(output).json_data
                self.assertEqual(len(parsed), 1)
                self.assertEqual(parsed[0]['url'], f'https://{new}/')
                self.assertEqual(parsed[0]['description'], data['description'])

    def test_invalid_json_ld_fails_instead_of_silently_skipping(self):
        for repo, old, new in PROPERTIES:
            with self.subTest(repo=repo):
                project = self.fixture(repo)
                (project / 'dist/index.html').write_text('<script type="application/ld+json">{bad}</script>', encoding='utf-8')
                result = self.build(project)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('JSONDecodeError', result.stderr)

    def test_existing_output_is_not_overwritten(self):
        for repo, old, new in PROPERTIES:
            with self.subTest(repo=repo):
                project = self.fixture(repo)
                (project / 'dist/index.html').write_text('<p>Original</p>', encoding='utf-8')
                self.assertEqual(self.build(project).returncode, 0)
                before = snapshot(project / '_site')
                result = self.build(project)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('_site already exists', result.stderr + result.stdout)
                self.assertEqual(snapshot(project / '_site'), before)


if __name__ == '__main__':
    unittest.main(verbosity=2)
