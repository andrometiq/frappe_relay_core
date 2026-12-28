import io
import sys
import unittest
from pathlib import Path

try:
    from PIL import Image
    from weasyprint import HTML
except ImportError:
    HTML = None

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@unittest.skipIf(HTML is None, 'WeasyPrint is not installed')
class ReportResourcesTest(unittest.TestCase):
    def render(self, body, images=None):
        from relay_core.report_resources import EmbeddedResources

        fetcher = EmbeddedResources(images)
        asked = []
        fetch = fetcher.fetch
        fetcher.fetch = lambda url, headers=None: asked.append(url) or fetch(url, headers)
        return HTML(string=body, url_fetcher=fetcher).write_pdf(), asked

    def test_embedded_image_is_in_the_pdf(self):
        raw = io.BytesIO()
        Image.new('RGB', (40, 40), 'red').save(raw, 'JPEG')
        body = '<img src="relay-image:one">'
        with_image, _ = self.render(body, {'relay-image:one': raw.getvalue()})
        without_image, _ = self.render(body)
        self.assertIn(b'/Image', with_image)
        self.assertNotIn(b'/Subtype /Image', without_image)

    def test_outside_resources_are_refused(self):
        from relay_core.report_resources import EmbeddedResources

        for url in ('file:///etc/hostname', 'http://127.0.0.1:9/a.png', 'data:text/plain,x'):
            with self.assertRaises(ValueError):
                EmbeddedResources().fetch(url)

        pdf, asked = self.render('<p>Text</p><img src="file:///etc/hostname">')
        self.assertTrue(pdf.startswith(b'%PDF'))
        self.assertEqual(asked, ['file:///etc/hostname'])


if __name__ == '__main__':
    unittest.main()
