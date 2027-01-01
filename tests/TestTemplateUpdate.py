from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import update_xwuid_echo_templates as updater
from wuwa_score import scoring
from wuwa_score.recognition import Echo, StatRow, TextBox, find_equipped_names


def template(name):
    return {
        "name": name,
        "score_max": [50, 51, 52],
        "main_props": {"1": {"攻击%": 0.5}, "3": {}, "4": {}},
        "sub_props": {"暴击": 2},
        "skill_weight": [1, 0, 0, 0],
    }


class TestTemplateUpdate(unittest.TestCase):
    def test_character_template_omits_generic_suffix_and_accepts_legacy_name(self):
        self.assertIn("心", scoring.template_names())
        self.assertNotIn("心-通用", scoring.template_names())
        self.assertEqual(scoring.find_template_name("心-通用"), "心")
        self.assertEqual(scoring.find_template_name("心"), "心")
        self.assertEqual(scoring.default_template(), "角色-通用")
        self.assertIn("散华-主/副c", scoring.template_names())

    def test_template_picker_groups_variants_in_reverse_debut_order(self):
        names = scoring.template_names()
        self.assertLess(names.index("露希尔"), names.index("安娜"))
        self.assertLess(names.index("安娜"), names.index("莉莉"))
        self.assertLess(names.index("莉莉"), names.index("珂莱塔"))
        variants = [index for index, name in enumerate(names) if name.startswith("洛瑟菈-")]
        self.assertEqual(variants, list(range(variants[0], variants[0] + 4)))
        self.assertEqual(names[-1], scoring.default_template())
        self.assertEqual(set(names), set(scoring._catalog.options))

    def test_rover_notes_keep_role_ids_and_resolve_legacy_names(self):
        cases = (
            ("雷主", "1309", "男漂"), ("雷主", "1310", "女漂"),
            ("风主", "1406", "男漂"), ("风主", "1408", "女漂"),
            ("光主", "1501", "男漂"), ("光主", "1502", "女漂"),
            ("暗主", "1604", "女漂"), ("暗主", "1605", "男漂"),
        )
        for role, role_id, note in cases:
            legacy = f"{role}-通用（{role_id}）"
            label = f"{role}（{note}）"
            with self.subTest(role_id=role_id):
                self.assertEqual(scoring.template_for_role_id(role_id), label)
                self.assertEqual(scoring.find_template_name(legacy), label)
                self.assertEqual(scoring.find_template_name(f"{role}-通用（{note}）"), label)
                self.assertNotIn(legacy, scoring.template_names())
                self.assertIs(scoring._selected_template(legacy), scoring._selected_template(label))
                self.assertEqual(scoring._selected_template(label)["name"], f"{role}-通用")

    def test_check_compares_effective_data_and_caches_image_only_changes(self):
        previous = {"source": {"commit": "old", "commit_timestamp": 100},
                    "templates": {"default": {"default": template("通用")}}, "conditions": {}}
        remote = {**previous, "source": {"commit": "new", "commit_timestamp": 200}}
        with tempfile.TemporaryDirectory() as folder, patch.object(updater, "ROOT", Path(folder)), \
                patch.object(updater, "git", return_value="new"), patch.object(updater, "read_resources") as read:
            installed = Path(folder) / "local.json"
            installed.write_text(json.dumps(previous))
            read.return_value = remote
            self.assertFalse(updater.templates_available(installed))
            self.assertFalse(updater.templates_available(installed))
            read.assert_called_once()
            previous["conditions"] = {"1001": [{"name": "old"}]}
            installed.write_text(json.dumps(previous))
            self.assertTrue(updater.templates_available(installed))
            self.assertEqual(json.loads(installed.read_bytes()), previous)
            self.assertFalse(updater.newer_templates(remote, previous))
            installed.write_text(json.dumps(remote))
            self.assertFalse(updater.templates_available(installed))
            self.assertEqual(read.call_count, 2)

    def test_reads_tracked_chinese_variant_and_conditions(self):
        conditions = [{"name": "试验"}]
        files = {
            "default/calc.json": template("角色-通用"),
            "1001/calc-试验.json": {**template("示例-试验"), "grade": {"SS": 45}},
            "1001/calc.json": template("示例-通用"),
            "1001/condition.json": conditions,
        }
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            tracked = []
            for name, record in files.items():
                relative = f"{updater.RESOURCE_PATH}/{name}"
                target = repo / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8-sig")
                tracked.append(relative)
            with patch.object(updater, "git", side_effect=["", "a" * 40, "1795885036", "\0".join(tracked)]):
                snapshot = updater.read_resources(repo)

        self.assertEqual("a" * 40, snapshot["source"]["commit"])
        self.assertEqual(1795885036, snapshot["source"]["commit_timestamp"])
        self.assertEqual(["default", "试验"], list(snapshot["templates"]["1001"]))
        self.assertEqual(template("示例-试验"), snapshot["templates"]["1001"]["试验"])
        self.assertEqual({"1001": conditions}, snapshot["conditions"])

    def test_check_preserves_snapshot_and_unrelated_source_commit_is_ignored(self):
        previous = {
            "source": {"commit": "a" * 40, "commit_timestamp": 100},
            "templates": {"default": {"default": template("角色-通用")}},
            "conditions": {},
        }
        latest = {
            "source": {"commit": "b" * 40, "commit_timestamp": 200},
            "templates": {**previous["templates"], "1001": {"default": template("示例-通用")}},
            "conditions": {},
        }
        with tempfile.TemporaryDirectory() as directory:
            snapshot = Path(directory) / "templates.json"
            updater.write_snapshot(snapshot, previous)
            with (patch.object(updater, "SNAPSHOT", snapshot),
                  redirect_stdout(io.StringIO()) as output, redirect_stderr(io.StringIO())):
                with patch.object(updater, "read_resources", return_value=latest):
                    updater.main(["--check", "--no-fetch"])
                    self.assertEqual(1, updater.main(["--verify-current", "--no-fetch"]))
                    self.assertEqual(previous, json.loads(snapshot.read_text(encoding="utf-8")))
                    self.assertIn("示例-通用", output.getvalue())
                    updater.main(["--no-fetch"])
                    self.assertEqual(latest, json.loads(snapshot.read_text(encoding="utf-8")))
                next_commit = {**latest, "source": {"commit": "c" * 40, "commit_timestamp": 300}}
                with patch.object(updater, "read_resources", return_value=next_commit):
                    self.assertEqual(0, updater.main(["--verify-current", "--no-fetch"]))
                    updater.main(["--no-fetch"])
                    self.assertEqual(latest, json.loads(snapshot.read_text(encoding="utf-8")))

    def test_rejects_zero_score_maximum(self):
        with self.assertRaisesRegex(ValueError, "score_max"):
            updater.read_template({**template("示例-通用"), "score_max": [50, 0, 52]}, "calc.json")

    def test_bundled_update_beats_older_cache_but_newer_cache_can_hot_reload(self):
        bundled = {
            "source": {"commit_timestamp": 200},
            "templates": {
                "default": {"default": template("角色-通用")},
                "1512": {"default": template("莉莉-通用")},
            },
        }
        old_templates = {"default": bundled["templates"]["default"]}
        with tempfile.TemporaryDirectory() as directory:
            bundled_path = Path(directory) / "templates.json"
            cached_path = Path(directory) / "live-templates.json"
            updater.write_snapshot(bundled_path, bundled)
            with (patch.object(scoring, "TEMPLATE_FILE", bundled_path),
                  patch.object(scoring, "LOCAL_TEMPLATE_FILE", cached_path),
                  patch.object(scoring, "_catalog", scoring._catalog)):
                for source in ({"commit": "a" * 40}, {"commit_timestamp": 100}, {"commit_timestamp": 200}):
                    updater.write_snapshot(cached_path, {"source": source, "templates": old_templates})
                    scoring.reload_templates()
                    self.assertIn("莉莉", scoring.template_names())

                newer = {
                    "source": {"commit_timestamp": 300},
                    "templates": {**bundled["templates"], "1001": {"default": template("示例-通用")}},
                }
                updater.write_snapshot(cached_path, newer)
                self.assertTrue(scoring.reload_templates())
                self.assertIn("示例", scoring.template_names())

    def test_reloads_weights_and_rematches_an_already_recognized_echo(self):
        badge = TextBox("示例装配中", .4, .85, .6, .03)
        row = StatRow("暴击", 10.5, "10.5%")
        echo = Echo(1, (), (row,), equipped_names=find_equipped_names([badge]))
        replacement = {"templates": {
            "1001": {"default": template("示例-通用")},
            "default": {"default": template("角色-通用")},
        }}
        with tempfile.TemporaryDirectory() as directory, patch.object(scoring, "_catalog", scoring._catalog):
            snapshot = Path(directory) / "templates.json"
            self.assertIsNone(echo.equipped_template)
            updater.write_snapshot(snapshot, replacement)
            self.assertTrue(scoring.reload_templates(snapshot))
            self.assertEqual("示例", echo.equipped_template)
            before = scoring.calculate_echo_score(echo.equipped_template, echo.cost, (), echo.sub_rows)
            self.assertFalse(scoring.reload_templates(snapshot))

            replacement["templates"]["1001"]["default"]["sub_props"]["暴击"] = 3
            updater.write_snapshot(snapshot, replacement)
            self.assertTrue(scoring.reload_templates(snapshot))
            after = scoring.calculate_echo_score(echo.equipped_template, echo.cost, (), echo.sub_rows)
            self.assertGreater(after.current_score, before.current_score)

            snapshot.write_text("{", encoding="utf-8")
            with self.assertRaises(ValueError):
                scoring.reload_templates(snapshot)
            self.assertEqual(after, scoring.calculate_echo_score(echo.equipped_template, echo.cost, (), echo.sub_rows))
