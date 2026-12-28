import unittest

from providers.atfbooru_provider import (
    extract_artist_links_from_html,
    extract_work_links_from_post,
)


class ProviderLinkTests(unittest.TestCase):
    def test_work_links_pixiv_id_and_source(self):
        a = extract_work_links_from_post({
            "id": 5,
            "pixiv_id": 123456,
            "source": "https://www.pixiv.net/artworks/999",
        })
        self.assertEqual(a[0]["link_type"], "pixiv_illust")
        self.assertEqual(a[0]["external_id"], "123456")
        b = extract_work_links_from_post({
            "id": 6,
            "pixiv_id": None,
            "source": "https://www.pixiv.net/en/artworks/146482569",
        })
        self.assertEqual(b[0]["external_id"], "146482569")
        c = extract_work_links_from_post({
            "id": 7, "source": "https://twitter.com/x/status/1",
        })
        self.assertEqual(c, [])
        d = extract_work_links_from_post({
            "id": 8, "source": None, "pixiv_id": 0,
        })
        self.assertEqual(d, [])

    def test_artist_html_links(self):
        html = (
            '<a href="https://www.pixiv.net/stacc/fruztal">pixiv</a>'
            '<a href="https://www.pixiv.net/users/9892909">pixiv2</a>'
            '<a href="https://twitter.com/fruztal">tw</a>'
        )
        links = extract_artist_links_from_html(html)
        self.assertEqual(
            links[0],
            {
                "link_type": "pixiv_user",
                "external_id": "9892909",
                "url": "https://www.pixiv.net/users/9892909",
            },
        )
        self.assertTrue(any(
            l["link_type"] == "pixiv_stacc" and l["external_id"] == "fruztal"
            for l in links
        ))
        self.assertEqual(extract_artist_links_from_html("<html>none</html>"), [])


if __name__ == "__main__":
    unittest.main()
