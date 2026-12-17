import json
import unittest
from unittest.mock import patch

from requests import Response

from services.feed_text import feed_json, repair_text
from services.game_details import _fetch_game_summary


class FeedTextTests(unittest.TestCase):
    def test_wrong_header_and_already_corrupt_fields_in_one_summary(self):
        response = Response()
        response.status_code = 200
        response.encoding = "ISO-8859-1"
        response._content = json.dumps({
            "plays": [{"text": "José RamÃ\xadrez scores — assist by DonÄ\x8diÄ\x87"}],
            "boxscore": {"players": [{"team": {"id": "1"}, "statistics": [{
                "labels": ["PTS"], "athletes": [
                    {"athlete": {"displayName": "Nikola JokiÄ‡"}, "stats": ["12"]}
                ],
            }]}]},
        }, ensure_ascii=False).encode("utf-8-sig")
        with patch("services.game_details.requests.get", return_value=response):
            data = _fetch_game_summary("nba", "123", {"1": "away"})
        self.assertEqual(data["plays"][0]["text"], "José Ramírez scores — assist by Dončić")
        self.assertEqual(data["box_score"]["players"]["away"][0]["rows"][0]["name"], "Nikola Jokić")

    def test_ncaa_rally_and_roster_spellings_agree(self):
        for name in ("KriÄ\x8dkoviÄ\x87", "Kriä\x8dkoviä\x87", "Kričković"):
            self.assertEqual(repair_text("Teodora " + name), "Teodora Kričković")
        self.assertEqual(repair_text("Määttä · João · Håland"), "Määttä · João · Håland")

    def test_valid_text_is_preserved_exactly(self):
        text = "Ángel · João · Łódź · François · 佐藤 · 김 · Саша · Café · Café · 🏐 · O’Neil · É… · Ó— · Ã Â"
        self.assertEqual(repair_text(text), text)

    def test_escaped_mixed_and_double_encoded_strings(self):
        response = Response()
        response._content = json.dumps(["GarcÃƒÂ\xada", "Oâ€™Neill", "Beyoncé · JosÃ©", 12, None]).encode()
        self.assertEqual(feed_json(response), ["García", "O’Neill", "Beyoncé · José", 12, None])
