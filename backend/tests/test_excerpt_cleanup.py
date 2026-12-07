import json
from unittest.mock import patch

from backend.app.graph.nodes import draft_node


def test_support_excerpt_cleans_entities_markup_list_marker_and_stop_prefix():
    passage = {
        "text": "- **Colva beach** &mdash; known for its _scenic beauty_.",
        "section": "See",
        "source_name": "Guide",
        "source_url": "https://example.test/guide",
    }
    answer = json.dumps({"days": [{"day": 1, "stops": [{
        "name": "Colva Beach", "area": "Goa", "kind": "sight",
        "outdoor": True, "passage_ids": [1], "notes": "Visit the shore.",
    }]}], "assumptions": []})
    state = {
        "request": {"destination": "Goa", "days": 1, "budget": 100000, "interests": [], "style": "relaxed"},
        "passages": [passage], "live_data": {}, "fake_model": None,
    }
    with patch("backend.app.graph.nodes.ask", return_value=answer):
        excerpt = draft_node(state)["draft"]["days"][0]["stops"][0]["excerpt"]
    assert excerpt == "Known for its scenic beauty."
    assert "&mdash;" not in excerpt and "**" not in excerpt and "_" not in excerpt
    assert not excerpt.startswith("-")
