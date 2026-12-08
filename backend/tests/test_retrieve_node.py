from unittest.mock import patch

from backend.app.graph.nodes import retrieve_node


def _state(request):
    return {
        "user_input": {},
        "request": request,
        "passages": [],
        "live_data": {},
        "draft": None,
        "feedback": [],
        "revisions": 0,
        "checks": [],
        "unresolved": [],
        "fake_model": None,
    }


def test_retrieve_node_builds_query_and_writes_passages():
    state = _state(
        {
            "destination": "Jaipur",
            "interests": ["forts", "food"],
        }
    )
    fort = {"text": "A fort", "section": "See", "source_url": "a"}
    food = {"text": "A meal", "section": "Eat", "source_url": "b"}
    with patch("backend.app.graph.nodes.expand_query", side_effect=lambda interests, city: " ".join(interests)), patch(
        "backend.app.graph.nodes.retrieve",
        side_effect=[[fort], [food], [fort], [food]],
    ) as mocked:
        result = retrieve_node(state)

    assert mocked.call_args_list[0].args == ("Jaipur", "Jaipur forts food")
    assert mocked.call_args_list[0].kwargs == {"k": 8}
    assert [call.args[1] for call in mocked.call_args_list] == [
        "Jaipur forts food", "forts", "food", "restaurants eat dining cuisine",
    ]
    assert result["passages"] == [fort, food]


def test_retrieve_node_skips_without_request():
    state = _state(None)
    with patch("backend.app.graph.nodes.retrieve") as mocked:
        result = retrieve_node(state)

    mocked.assert_not_called()
    assert result["passages"] == []


def test_retrieve_node_builds_candidate_ids_from_interest_and_baseline_results():
    request = {"destination": "Jaipur", "interests": ["history"]}
    interest = {
        "text": "- Amber Fort &mdash; Amber Fort offers a historic visitor experience with views over the old town.",
        "section": "See", "source_name": "Interest Guide", "source_url": "https://example.test/interest",
    }
    baseline = [{
        "text": f"- {name} &mdash; {name} offers a clear visitor experience with useful details about this place.",
        "section": "See", "source_name": f"Guide {index}", "source_url": f"https://example.test/{index}",
    } for index, name in enumerate([
        "Lake Garden", "Old Palace", "Hill View", "River Park", "Stone Museum", "Blue Temple",
    ])]
    with patch("backend.app.graph.nodes.expand_query", side_effect=lambda interests, city: " ".join(interests)), \
         patch("backend.app.graph.nodes.retrieve", side_effect=[[interest], []]), \
         patch("backend.app.graph.nodes.retrieve_baseline_passages", return_value=baseline):
        result = retrieve_node(_state(request))

    assert result["candidates"]
    assert result["candidates"][0]["name"] == "Amber Fort"
    assert all(candidate["id"] == index for index, candidate in enumerate(result["candidates"], 1))
    assert len(result["passages"]) == 7
