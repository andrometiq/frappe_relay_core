"""Resources a report PDF may load: only the bytes the report itself passes in."""

from weasyprint.urls import URLFetcher, URLFetcherResponse


class EmbeddedResources(URLFetcher):
    def __init__(self, images=None):
        super().__init__(allowed_protocols=())
        self.images = images or {}

    def fetch(self, url, headers=None):
        if url not in self.images:
            raise ValueError('External report resources are not allowed')
        return URLFetcherResponse(url, self.images[url], {'Content-Type': 'image/jpeg'})
