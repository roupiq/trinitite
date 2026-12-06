import asyncio
import gzip
import json
import tempfile
import unittest
from pathlib import Path

from trinitite.agent import CrisisAgent
from trinitite.knowledge import LocalKnowledgeBase
from trinitite.routing import RoutePlanningError, WarsawRouter


class WarsawRouterTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary_directory.name)
        self.map_path = self.root / "warsaw.json.gz"
        data = {
            "source": "OpenStreetMap",
            "bbox": {"south": 51.9, "west": 20.8, "north": 52.1, "east": 21.2},
            "nodes": [
                {"id": "a", "lat": 52.0, "lon": 21.0},
                {"id": "b", "lat": 52.0, "lon": 21.01},
                {"id": "c", "lat": 52.01, "lon": 21.01},
                {"id": "d", "lat": 52.0, "lon": 21.02},
            ],
            "edges": [
                self._edge("a", "b", "S8", 700, "motorway"),
                self._edge("b", "d", "S8", 700, "motorway"),
                self._edge("a", "c", "Aleja Lokalna", 900, "primary"),
                self._edge("c", "d", "Aleja Lokalna", 900, "primary"),
                self._edge("b", "a", "S8", 700, "motorway"),
                self._edge("d", "b", "S8", 700, "motorway"),
                self._edge("c", "a", "Aleja Lokalna", 900, "primary"),
                self._edge("d", "c", "Aleja Lokalna", 900, "primary"),
            ],
            "places": [
                {"names": ["Punkt A"], "lat": 52.0, "lon": 21.0},
                {"names": ["Punkt B"], "lat": 52.0, "lon": 21.02},
            ],
        }
        with gzip.open(self.map_path, "wt", encoding="utf-8") as handle:
            json.dump(data, handle)
        self.router = WarsawRouter(self.map_path)

    def tearDown(self):
        self.temporary_directory.cleanup()

    @staticmethod
    def _edge(source, target, name, length, highway):
        coordinates = {
            "a": [52.0, 21.0],
            "b": [52.0, 21.01],
            "c": [52.01, 21.01],
            "d": [52.0, 21.02],
        }
        return {
            "u": source,
            "v": target,
            "length_m": length,
            "name": [name],
            "ref": [name] if name == "S8" else [],
            "highway": [highway],
            "osmid": [f"{source}-{target}"],
            "coordinates": [coordinates[source], coordinates[target]],
        }

    def test_route_avoids_user_blocked_highway(self):
        route = self.router.plan_route("Punkt A", "Punkt B", avoid_roads=["S8"])

        self.assertIn("Aleja Lokalna", [step["road"] for step in route["steps"]])
        self.assertNotIn("S8", [step["road"] for step in route["steps"]])
        self.assertEqual(route["avoided_roads"], ["S8"])
        self.assertEqual(route["attribution"], "© OpenStreetMap contributors")

    def test_persisted_closure_is_used_and_expires(self):
        closure = self.router.report_closure(
            "S8", "Reported blocked", duration_minutes=30
        )

        route = self.router.plan_route("Punkt A", "Punkt B")

        self.assertEqual(closure["source"], "user-reported")
        self.assertNotIn("S8", [step["road"] for step in route["steps"]])
        self.assertIn("Aleja Lokalna", [step["road"] for step in route["steps"]])
        self.assertEqual(self.router.clear_closure("S8"), 1)

    def test_coordinates_are_supported_and_out_of_bounds_are_rejected(self):
        route = self.router.plan_route("52.0, 21.0", "52.0, 21.02")
        self.assertGreater(route["distance_km"], 0)

        with self.assertRaises(RoutePlanningError):
            self.router.plan_route("50.0, 19.0", "Punkt B")

    def test_unknown_closure_road_is_rejected(self):
        with self.assertRaises(RoutePlanningError):
            self.router.report_closure("A99", "Reported blocked")

    def test_house_number_uses_exact_street_as_an_approximate_point(self):
        route = self.router.plan_route(
            "Aleja Lokalna 12 w Warszawie",
            "Punkt B",
        )
        search = self.router.search_locations("Aleja Lokalna 12 w Warszawie")

        self.assertIn("Aleja Lokalna", route["origin"])
        self.assertIn("12", route["origin"])
        self.assertGreaterEqual(route["coordinates"][0][0], 51.9)
        self.assertEqual(len(search["matches"]), 1)
        self.assertEqual(search["matches"][0]["kind"], "road")
        self.assertIn("przybliżony punkt", search["matches"][0]["name"])
        self.assertGreaterEqual(search["matches"][0]["coordinates"][0], 51.9)

    def test_unknown_house_number_does_not_fuzzy_match_another_street(self):
        with self.assertRaisesRegex(RoutePlanningError, "not in the offline map"):
            self.router.plan_route("Tides Street 8", "Punkt B")

        self.assertEqual(self.router.search_locations("The Tides")["matches"], [])

    def test_agent_exposes_route_tool_and_returns_deterministic_route_details(self):
        class RouteModel:
            def __init__(self):
                self.calls = 0
                self.tool_names = []

            def chat(self, messages, tools):
                self.calls += 1
                self.tool_names = [
                    tool["function"]["name"] for tool in tools
                ]
                if self.calls == 1:
                    return {
                        "content": "",
                        "tool_calls": [
                            {
                                "function": {
                                    "name": "plan_route",
                                    "arguments": {
                                        "origin": "Punkt A",
                                        "destination": "Punkt B",
                                        "avoid_roads": ["S8"],
                                    },
                                }
                            }
                        ],
                    }
                return {"content": "Trasa wyznaczona.", "tool_calls": []}

        model = RouteModel()
        agent = CrisisAgent(
            LocalKnowledgeBase(self.root / "empty-knowledge"),
            model=model,
            router=self.router,
        )
        updates = []

        async def authorize_report(call_id, report):
            return False

        async def on_tool_update(call_id, name, arguments, result, status):
            updates.append((name, result, status))

        answer = asyncio.run(
            agent.answer(
                "Plan a route from Punkt A to Punkt B avoiding S8.",
                authorize_report=authorize_report,
                on_tool_update=on_tool_update,
            )
        )

        self.assertEqual(model.calls, 0)
        self.assertIn("Aleja Lokalna", answer)
        self.assertTrue(any(name == "plan_route" and status == "completed" for name, _, status in updates))

    def test_explicit_route_request_uses_router_without_model_generation(self):
        class UnusedModel:
            def chat(self, messages, tools):
                raise AssertionError("Explicit route requests should not use generation.")

        agent = CrisisAgent(
            LocalKnowledgeBase(self.root / "empty-knowledge"),
            model=UnusedModel(),
            router=self.router,
        )
        updates = []

        async def authorize_report(call_id, report):
            return False

        async def on_tool_update(call_id, name, arguments, result, status):
            updates.append((name, result, status))

        answer = asyncio.run(
            agent.answer(
                "Wyznacz trasę samochodową między Aleja Lokalna 12 w Warszawie "
                "a Punkt B, omijając S8.",
                authorize_report=authorize_report,
                on_tool_update=on_tool_update,
            )
        )

        self.assertIn("Trasa OSM: Aleja Lokalna (przybliżony adres 12) → Punkt B", answer)
        self.assertIn("Aleja Lokalna", answer)
        self.assertIn("Pominięte drogi: S8", answer)
        self.assertTrue(
            any(name == "plan_route" and status == "completed" for name, _, status in updates)
        )

    def test_agent_can_search_the_offline_map_without_knowledge_matches(self):
        class MapModel:
            def __init__(self):
                self.calls = 0
                self.tool_names = []

            def chat(self, messages, tools):
                self.calls += 1
                self.tool_names = [
                    tool["function"]["name"] for tool in tools
                ]
                if self.calls == 1:
                    return {
                        "content": "",
                        "tool_calls": [
                            {
                                "function": {
                                    "name": "search_map",
                                    "arguments": {"query": "Punkt A"},
                                }
                            }
                        ],
                    }
                return {"content": "Punkt A jest na mapie.", "tool_calls": []}

            def embed(self, texts):
                return [[1.0, 0.0] for _ in texts]

        model = MapModel()
        agent = CrisisAgent(
            LocalKnowledgeBase(self.root / "empty-knowledge"),
            model=model,
            router=self.router,
        )

        async def authorize_report(call_id, report):
            return False

        async def on_tool_update(call_id, name, arguments, result, status):
            return None

        answer = asyncio.run(
            agent.answer(
                "Gdzie znajduje się Punkt A?",
                authorize_report=authorize_report,
                on_tool_update=on_tool_update,
            )
        )

        self.assertIn("search_map", model.tool_names)
        self.assertIn("Punkt A jest na mapie.", answer)
        self.assertIn("Punkt A (place, 52.00000, 21.00000)", answer)
        self.assertIn("nie ma lokalnych cytowań", answer)

    def test_explicit_map_lookup_uses_the_tool_before_model_generation(self):
        class UnusedModel:
            def chat(self, messages, tools):
                raise AssertionError("Explicit map lookups should not need generation.")

        agent = CrisisAgent(
            LocalKnowledgeBase(self.root / "empty-knowledge"),
            model=UnusedModel(),
            router=self.router,
        )
        updates = []

        async def authorize_report(call_id, report):
            return False

        async def on_tool_update(call_id, name, arguments, result, status):
            updates.append((name, status))

        answer = asyncio.run(
            agent.answer(
                "Znajdź na mapie ulicę Punkt A.",
                authorize_report=authorize_report,
                on_tool_update=on_tool_update,
            )
        )

        self.assertIn("Punkt A (place), 52.00000, 21.00000", answer)
        self.assertIn(("search_map", "completed"), updates)

    def test_agent_does_not_save_closure_without_operator_approval(self):
        class ClosureModel:
            def __init__(self):
                self.calls = 0

            def chat(self, messages, tools):
                self.calls += 1
                if self.calls == 1:
                    return {
                        "content": "",
                        "tool_calls": [
                            {
                                "function": {
                                    "name": "report_road_closure",
                                    "arguments": {
                                        "road_name": "S8",
                                        "reason": "Testowe zgłoszenie",
                                    },
                                }
                            }
                        ],
                    }
                return {"content": "Nie zapisano zgłoszenia.", "tool_calls": []}

            def embed(self, texts):
                return [[1.0, 0.0] for _ in texts]

        agent = CrisisAgent(
            LocalKnowledgeBase(self.root / "empty-knowledge"),
            model=ClosureModel(),
            router=self.router,
        )
        permissions = []

        async def authorize_change(call_id, description):
            permissions.append(description)
            return False

        async def on_tool_update(call_id, name, arguments, result, status):
            return None

        asyncio.run(
            agent.answer(
                "Zgłoś zamknięcie S8.",
                authorize_report=authorize_change,
                authorize_change=authorize_change,
                on_tool_update=on_tool_update,
            )
        )

        self.assertEqual(len(permissions), 1)
        self.assertFalse(self.router.closures_path.exists())


if __name__ == "__main__":
    unittest.main()
