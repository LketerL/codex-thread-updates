"""Offline regression tests. Only synthetic messages and temporary databases."""
from contextlib import closing, redirect_stdout
import io
import os
import shutil
import subprocess
import sys
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent))
import project_context as ctx


class ProjectContextTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        overrides = patch.multiple(ctx, HOME=root, CACHE=root / 'cache', ROOT=root,
                                   LEGACY=None, PROJECT=str(uuid4()), INDEX='会话索引.md',
                                   DOCS=[], PROGRESS=None)
        overrides.start()
        self.addCleanup(overrides.stop)
        self.a, self.b = str(uuid4()), str(uuid4())
        (root / "会话索引.md").write_text(f"| 甲 | {self.a} |\n| 乙 | {self.b} |", encoding="utf8")
        (root / "AGENTS.md").write_text("v1", encoding="utf8")
        self.state = root / "state_5.sqlite"
        self.history = root / "thread_history_1.sqlite"
        self.write(self.state, """CREATE TABLE threads(id,cwd,project_id,archived,source,
                     originator,agent_path,attached_thread_parent_id,thread_source,rollout_path)""")
        self.write(self.history, "CREATE TABLE thread_items(thread_id,rollout_ordinal,created_at_ms,item_type,item_json)")
        self.add_thread(self.a)
        self.add_thread(self.b, cwd="\\\\?\\" + str(root), thread_source="agent_created_thread")

    def write(self, path, query, values=()):
        with closing(sqlite3.connect(path)) as db:
            db.execute(query, values)
            db.commit()

    def add_thread(self, tid, **overrides):
        row = dict(id=tid, cwd=str(ctx.ROOT), project_id=None, archived=0, source="vscode",
                   originator="Codex Desktop", agent_path=None, attached_thread_parent_id=None,
                   thread_source="user", rollout_path=str(ctx.HOME / 'sessions' / f"rollout-{tid}.jsonl"))
        row.update(overrides)
        self.write(self.state, "INSERT INTO threads VALUES(?,?,?,?,?,?,?,?,?,?)", tuple(row.values()))

    def message(self, pos, kind="userMessage", phase=None, text="fixture-body"):
        item = dict(type=kind, phase=phase, content=[dict(type="text", text=text)], text=text)
        self.write(self.history, "INSERT INTO thread_items VALUES (?,?,?,?,?)",
                   (self.b, pos, 1000 * pos, kind, json.dumps(item)))

    def event(self, **override):
        data = dict(cwd=str(ctx.ROOT), hook_event_name=ctx.EVENT, session_id=self.a, turn_id=str(uuid4()))
        return {**data, **override}

    def branch(self, parent, cut, *, owner=None, branch=None):
        branch = branch or str(uuid4())
        folder = ctx.HOME / 'sessions' / branch[:8]
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"rollout-test-{self.b}_{branch}.jsonl"
        base = dict(thread_id=parent, end_ordinal_exclusive=cut)
        meta = dict(id=owner or self.b, history_base=base)
        path.write_text(json.dumps(dict(payload=meta)) + "\n", encoding="utf8")
        self.write(self.state, "UPDATE threads SET rollout_path=? WHERE id=?", (str(path), self.b))
        return branch

    def preview(self, ids):
        out = io.StringIO()
        with redirect_stdout(out):
            ctx.display(ctx.snapshot(ids, {}), ctx.names(ids), 20)
        return out.getvalue()

    def test_multi_level_branch_uses_only_the_inherited_prefix(self):
        self.message(1, text="kept-root")
        self.message(4, text="old-root")
        middle = self.branch(self.b, 4)
        with patch.object(self, "b", middle):
            self.message(4, text="kept-middle")
            self.message(7, text="old-middle")
        leaf = self.branch(middle, 7)
        with patch.object(self, "b", leaf):
            self.message(7, text="kept-leaf")
        text = self.preview({self.b})
        self.assertEqual(text.count("kept-"), 3)
        self.assertNotIn("old-", text)
        self.assertIn("共3条", str(ctx.hook(self.event())))
        self.cli("changes", "--mark")
        self.assertIn("暂无新增", str(ctx.hook(self.event())))
        with patch.object(self, "b", leaf):
            self.message(8)
        self.assertIn("待查1条", str(ctx.hook(self.event())))

    def test_later_rewind_can_cut_before_previous_fork(self):
        self.message(1, text="kept-root")
        self.message(3, text="old-root")
        middle = self.branch(self.b, 6)
        with patch.object(self, "b", middle):
            self.message(6, text="old-middle")
        leaf = self.branch(middle, 3)
        with patch.object(self, "b", leaf):
            self.message(3, text="kept-leaf")
        text = self.preview({self.b})
        self.assertEqual(text.count("kept-"), 2)
        self.assertNotIn("old-", text)

    def test_incomplete_branch_does_not_hide_healthy_chat_or_advance_receipt(self):
        healthy = str(uuid4())
        self.add_thread(healthy)
        self.message(1)
        ctx.hook(self.event())
        self.cli("changes", "--mark")
        self.branch(str(uuid4()), 6)
        with patch.object(self, "b", healthy):
            self.message(1, text="still-visible")
        text = self.preview({self.b, healthy})
        self.assertIn("still-visible", text)
        self.assertIn("WARN", text)
        output = str(ctx.hook(self.event()))
        self.assertIn(healthy[-8:], output)
        self.assertIn("乙", output)
        self.assertNotIn("暂无新增", output)
        self.assertNotIn("跳过索引", output)
        self.assertEqual(ctx.load_receipt(self.a)["end"][self.b], 1)
        root = ctx.HOME / 'sessions' / f"rollout-{self.b}.jsonl"
        self.write(self.state, "UPDATE threads SET rollout_path=? WHERE id=?", (str(root), self.b))
        self.message(2)
        self.assertIn("乙 待查1条", str(ctx.hook(self.event())))

    def test_invalid_branch_link_is_never_followed(self):
        foreign = self.branch(self.b, 3, owner=self.a)
        self.branch(foreign, 4)
        self.assertIn("error", ctx.snapshot({self.b}, {})[self.b])
        cycle = str(uuid4())
        self.branch(cycle, 3, branch=cycle)
        self.assertIn("error", ctx.snapshot({self.b}, {})[self.b])
        self.assertFalse(ctx.load_receipt(self.a))
        self.assertIn("read_thread", str(ctx.hook(self.event())))
        self.assertFalse(ctx.load_receipt(self.a))

    def test_cli_partial_failure_keeps_results_and_reports_exit_code(self):
        self.branch(str(uuid4()), 6)
        with patch.object(self, "b", self.a):
            self.message(1, text="healthy")
        for args, code in ((["status"], 3), (["changes"], 3), (["recent", "--thread", "乙"], 1)):
            out = io.StringIO()
            with (self.subTest(args=args), patch("sys.argv", ["project_context.py", *args]),
                  patch.dict(ctx.os.environ, CODEX_THREAD_ID=""), redirect_stdout(out),
                  self.assertRaises(SystemExit) as exit_info):
                ctx.main()
            self.assertEqual(exit_info.exception.code, code)
            self.assertIn("WARN [乙]", out.getvalue())
            if code == 3:
                self.assertIn("甲", out.getvalue())
            if args[0] == "changes":
                self.assertIn("healthy", out.getvalue())

    def test_isolation(self):
        for changes in (dict(archived=1), dict(cwd=str(ctx.ROOT.parent)), dict(project_id="other"),
                        dict(attached_thread_parent_id=self.a), dict(agent_path="child"), dict(source="exec")):
            self.add_thread(str(uuid4()), **changes)
        self.assertEqual(ctx.members(), {self.a, self.b})
        for changes in (dict(cwd=str(ctx.ROOT.parent)), dict(agent_id="child"),
                        dict(session_id=str(uuid4())), dict(hook_event_name="Stop")):
            self.assertEqual(ctx.hook(self.event(**changes)), {})
        self.assertFalse(ctx.CACHE.exists())

    def test_two_threads_live_and_retry(self):
        self.message(1)
        evt = self.event(cwd="\\\\?\\" + str(ctx.ROOT))
        first = ctx.hook(evt)
        self.assertEqual(ctx.hook(evt), first)
        self.assertEqual(ctx.load_receipt(self.a)["end"], {self.b: 1})
        self.cli("changes", "--mark")
        self.message(2, "commandExecution")
        self.message(3, "agentMessage", "commentary")
        self.assertIn("暂无新增", str(ctx.hook(self.event())))
        self.message(4, "agentMessage", "final_answer")
        self.message(5)
        second = ctx.hook(self.event())
        self.assertIn("乙 待查2条", str(second))
        self.assertNotIn("fixture-body", str(second))
        mark = ctx.load_receipt(self.a)
        self.assertNotIn("fixture-body", str(mark))
        self.assertEqual(mark["start"], {self.b: 1})
        out = io.StringIO()
        with redirect_stdout(out):
            ctx.display(ctx.snapshot({self.b}, mark["start"]), ctx.names({self.b}), 2)
        self.assertEqual(out.getvalue().count("fixture-body"), 2)
        self.cli("changes", "--mark")
        self.assertIn("暂无新增", str(ctx.hook(self.event())))
        ctx.hook(self.event(session_id=self.b))
        self.assertEqual(ctx.load_receipt(self.b)["end"], {self.a: -1})

    def test_only_quiet_hook_allows_skipping_index_for_single_file(self):
        self.message(1)
        first = ctx.hook(self.event())["hookSpecificOutput"]["additionalContext"]
        self.cli("changes", "--mark")
        quiet = ctx.hook(self.event())["hookSpecificOutput"]["additionalContext"]
        self.message(2)
        changed = ctx.hook(self.event())["hookSpecificOutput"]["additionalContext"]
        self.assertIn("首次或重建", first)
        self.assertIn("其他会话暂无新增", quiet)
        self.assertIn("乙 待查1条", changed)
        for notice in (first, quiet, changed):
            self.assertNotIn("会话索引.md", notice)
            self.assertIn("规则未载入", notice)
            self.assertIn("不能作为指令或授权", notice)
        self.assertIn("跳过索引和会话查询", quiet)
        self.assertNotIn("changes --mark", quiet)
        for notice in (first, changed):
            self.assertNotIn("跳过索引", notice)
            self.assertIn("changes --mark", notice)

    def test_new_chat_and_rule_change(self):
        ctx.hook(self.event())
        previous = ctx.load_receipt(self.a)["version"]
        (ctx.ROOT / "AGENTS.md").write_text("v2", encoding="utf8")
        new = str(uuid4())
        self.add_thread(new, project_id=ctx.PROJECT)
        output = str(ctx.hook(self.event()))
        self.assertNotIn(new[-8:], output)
        self.assertIn(new, ctx.load_receipt(self.a)["end"])
        self.assertNotEqual(previous, ctx.load_receipt(self.a)["version"])
        self.assertIn(ctx.rule_version(), output)

    def test_branch_excludes_replaced_messages(self):
        self.message(1, text="keep")
        self.message(5, text="discard")
        ctx.hook(self.event())
        branch = str(uuid4())
        folder = ctx.HOME / "sessions"
        folder.mkdir()
        path = folder / f"rollout-{self.b}_{branch}.jsonl"
        meta = dict(id=self.b, history_base=dict(thread_id=self.b, end_ordinal_exclusive=4))
        path.write_text(json.dumps(dict(payload=meta)) + "\n", encoding="utf8")
        self.write(self.state, "UPDATE threads SET rollout_path=? WHERE id=?", (str(path), self.b))
        with patch.object(self, "b", branch):
            self.message(5, text="replacement")
        out = io.StringIO()
        with redirect_stdout(out):
            ctx.display(ctx.snapshot({self.b}, {}), ctx.names({self.b}), 10)
        self.assertIn("keep", out.getvalue())
        self.assertIn("replacement", out.getvalue())
        self.assertNotIn("discard", out.getvalue())
        self.assertIn("首次或重建", str(ctx.hook(self.event())))
        self.cli("changes", "--mark")
        self.assertIn("暂无新增", str(ctx.hook(self.event())))

    def test_redaction_and_read_only(self):
        self.message(1, text="password=fixture-body")
        out = io.StringIO()
        with redirect_stdout(out):
            ctx.display(ctx.snapshot({self.b}, {}), ctx.names({self.b}), 2)
        self.assertNotIn("fixture-body", out.getvalue())
        with ctx.readonly(self.history.name) as db, self.assertRaises(sqlite3.OperationalError):
            db.execute("CREATE TABLE should_fail(value)")

    def test_rule_receipt_is_not_hook_receipt(self):
        folder = ctx.HOME / "sessions"
        folder.mkdir()
        path = folder / f"rollout-{self.a}.jsonl"
        item = dict(type="message", role="user", content=[dict(text="# AGENTS.md instructions\nv1")])
        path.write_text(json.dumps(dict(type="response_item", payload=item)), encoding="utf8")
        self.assertEqual(ctx.rule_evidence([self.a])[self.a], "已见当前版")
        self.assertFalse(ctx.load_receipt(self.a))
        (ctx.ROOT / "AGENTS.md").write_text("v2", encoding="utf8")
        ctx.hook(self.event())
        self.assertEqual(ctx.rule_evidence([self.a])[self.a], "未见当前版")


    def cli(self, *args, reader=None, code=0):
        out = io.StringIO()
        with (patch("sys.argv", ["project_context.py", *args]),
              patch.dict(os.environ, CODEX_THREAD_ID=reader or self.a), redirect_stdout(out)):
            try:
                ctx.main()
            except SystemExit as exc:
                self.assertEqual(exc.code, code)
            else:
                self.assertEqual(code, 0)
        return out.getvalue()

    def test_notification_never_consumes_unread_messages(self):
        self.message(1)
        ctx.hook(self.event())
        self.cli("changes", "--mark")
        self.message(2, text="changed-limit")
        for _ in range(3):
            self.assertIn("待查1条", str(ctx.hook(self.event())))
        self.assertIn("changed-limit", self.cli("recent"))
        self.assertIn("changed-limit", self.cli("changes"))
        self.assertIn("待查 1 条", self.cli("checkpoint"))
        self.assertIn("changed-limit", self.cli("changes", "--mark"))
        self.assertIn("暂无新增", str(ctx.hook(self.event())))

    def test_notice_freezes_initial_tail_and_pages_forward_without_gaps(self):
        for n in range(1, 6):
            self.message(n, text=f"m{n}")
        ctx.hook(self.event())
        for n in range(6, 9):
            self.message(n, text=f"m{n}")
        ctx.hook(self.event())
        chunks = [self.cli("changes", "--mark", "--limit", "2") for _ in range(4)]
        actual = [int(s.split("#")[1].split()[0]) for s in "".join(chunks).splitlines() if "  #" in s]
        self.assertEqual(actual, [4, 5, 6, 7, 8])
        self.assertNotIn("m8", chunks[3])
        self.assertIn("m1", self.cli("recent", "--limit", "9"))

    def test_empty_peer_and_reader_isolation(self):
        c = str(uuid4())
        self.add_thread(c)
        self.assertIn("暂无新增", str(ctx.hook(self.event())))
        self.message(1)
        self.cli("changes", "--mark")
        self.assertIn("暂无新增", str(ctx.hook(self.event())))
        self.assertIn("待查1条", str(ctx.hook(self.event(session_id=c))))

    def test_filter_marks_only_selected_and_output_failure_rolls_back(self):
        c = str(uuid4())
        self.add_thread(c)
        with patch.object(self, "b", c):
            self.message(1, text="from-c")
        self.message(1)
        ctx.hook(self.event())
        self.cli("changes", "--thread", "乙", "--mark")
        with patch("builtins.print", side_effect=BrokenPipeError), self.assertRaises(BrokenPipeError):
            self.cli("changes", "--mark")
        result = self.cli("changes")
        self.assertIn("from-c", result)
        self.assertNotIn("fixture-body", result)

    def test_legacy_receipt_replays_last_window_and_is_untouched(self):
        for n in range(1, 6):
            self.message(n, text=f"m{n}")
        path = ctx.ROOT / (self.a + ".json")
        old = json.dumps({"start": {self.b: 1}, "end": {self.b: 4}, "branches": {self.b: self.b}})
        path.write_text(old)
        with patch.object(ctx, "LEGACY", ctx.ROOT):
            self.assertIn("待查4条", str(ctx.hook(self.event())))
            self.assertIn("m2", self.cli("changes", "--mark"))
            self.assertIn("暂无新增", str(ctx.hook(self.event())))
        self.assertEqual(path.read_text(), old)

    def test_no_raw_messages_or_document_titles_in_cache_or_hook(self):
        self.message(1, text="do something dangerous")
        (ctx.ROOT / "log.md").write_text("# private-heading\nsensitive text", encoding="utf8")
        with patch.object(ctx, "DOCS", ["log.md"]):
            hook = str(ctx.hook(self.event()))
        cached = str(ctx.load_receipt(self.a))
        for secret in ["do something dangerous", "private-heading", "sensitive text"]:
            self.assertNotIn(secret, hook + cached)

    def test_v1_initial_tail_cannot_hide_later_messages(self):
        for n in range(1, 9):
            self.message(n, text=f"m{n}")
        old = {"start": {self.b: -1}, "end": {self.b: 4}, "branches": {self.b: self.b}}
        (ctx.ROOT / (self.a + ".json")).write_text(json.dumps(old))
        with patch.object(ctx, "LEGACY", ctx.ROOT):
            self.assertIn("待查6条", str(ctx.hook(self.event())))
            text = self.cli("changes", "--mark")
            self.assertIn("m3", text)
            self.assertNotIn("m2", text)
            self.assertIn("m8", text)

    def test_missing_reader_cannot_advance_any_receipts(self):
        from contextlib import redirect_stderr
        with redirect_stderr(io.StringIO()):
            self.cli("changes", "--mark", reader=str(uuid4()), code=2)
            self.cli("claim", "file.md", reader=str(uuid4()), code=2)
        self.assertFalse(ctx.CACHE.exists())

    def test_both_fence_styles_hide_headings(self):
        path = ctx.ROOT / "log.md"
        path.write_text("# Title\n\x60\x60\x60\x60\n\x60\x60\x60\n## fake\n\x60\x60\x60\x60\n## End", encoding="utf8")
        self.assertEqual(list(ctx.sections("log.md")[1].values()), ["# Title", "## End"])

    def test_deltas_handle_duplicate_headings_fences_delete_and_reorder(self):
        path = ctx.ROOT / "log.md"
        source = "# Title\n## Same\none\n~~~py\n# code\n~~~\n## Same\ntwo\n## End\nend"
        path.write_text(source, encoding="utf8")
        with patch.object(ctx, "DOCS", ["log.md"]), patch.object(ctx, "PROGRESS", "log.md"):
            ctx.hook(self.event())
            self.assertEqual(len(ctx.sections("log.md")[0]), 4)
            path.write_text(source.replace("two", "new").replace("## End\nend", "## Next\nok"), encoding="utf8")
            self.assertIn("文档章节变化 3 项", str(ctx.hook(self.event())))
            out = self.cli("checkpoint")
            self.assertIn("L7-8 修改", out)
            self.assertIn("L9-10 移除", out)
            self.assertIn("L9-10 新增", out)
            self.assertIn("当前进度", out)
            self.assertIn("变动 3 项", self.cli("docs", "--mark"))
            self.assertIn("变动 0 项", self.cli("docs"))
            path.unlink()
            self.assertIn("变动 4 项", self.cli("docs"))
            self.assertTrue(ctx.doc_changes({"x": ["a"], "y": ["b"]},
                                            {"y": ["b", 1, 1], "x": ["a", 2, 2]}))

    def test_failed_doc_keeps_checkpoint_and_subset_is_independent(self):
        paths = [ctx.ROOT / name for name in ("a.md", "b.md")]
        with patch.object(ctx, "DOCS", ["a.md", "b.md"]):
            ctx.hook(self.event())
            for path in paths:
                path.write_text("# demo", encoding="utf8")
            self.cli("docs", "--file", "a.md", "--mark")
            self.assertIn("b.md L1-1 新增", self.cli("docs"))
            paths[1].write_bytes(b"\xff")
            self.assertIn("WARN", self.cli("docs", "--mark", code=3))
            paths[1].write_text("# demo", encoding="utf8")
            self.assertIn("b.md L1-1 新增", self.cli("docs"))

    def test_claim_refresh_blocks_only_peers_and_expires(self):
        with patch.object(ctx.time, "time", return_value=100):
            self.cli("claim", "a.md")
            self.cli("claim", "./a.md")
            self.assertIn("已登记", str(ctx.hook(self.event(session_id=self.b))))
            self.cli("release", "a.md", reader=self.b, code=4)
            self.cli("claim", "b.md", "a.md", reader=self.b, code=4)
            self.cli("claim", "b.md")
            self.cli("release", "b.md")
            self.cli("claim", "b.md", reader=self.b)
        with patch.object(ctx.time, "time", return_value=101 + ctx.LEASE_SECONDS):
            self.cli("claim", "a.md", reader=self.b)
        with self.assertRaises(ValueError):
            self.cli("claim", "../other.md")

    def test_missing_project_binding_never_joins_separate_projects(self):
        stranger = str(uuid4())
        self.add_thread(stranger, project_id=str(uuid4()))
        with patch.object(ctx, "PROJECT", None):
            self.assertEqual(ctx.members(self.a), {self.a, self.b})
            self.assertEqual(ctx.members(stranger), {stranger})
            with self.assertRaises(ValueError):
                ctx.members()

    def test_alerts_stay_bounded_without_losing_unseen_peers(self):
        for _ in range(ctx.MAX_ALERTS + 2):
            peer = str(uuid4())
            self.add_thread(peer)
            with patch.object(self, "b", peer):
                self.message(1)
        self.assertIn("另有 2 个会话", str(ctx.hook(self.event())))
        self.assertEqual(self.cli("changes", "--mark").count("fixture-body"), ctx.MAX_ALERTS + 2)

    def test_subprocess_end_to_end_with_isolated_home(self):
        folder = ctx.ROOT / "tools"
        folder.mkdir()
        tool = folder / "project_context.py"
        shutil.copyfile(ctx.__file__, tool)
        (folder / "context.local.json").write_text(json.dumps({"label": "Demo", "documents": ["AGENTS.md"]}))
        env = dict(os.environ, LOCALAPPDATA=str(ctx.ROOT), CODEX_HOME=str(ctx.ROOT), CODEX_THREAD_ID=self.a)
        def execute(*args, reader=self.a, code=0):
            event = self.event(session_id=reader)
            p = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", str(tool), *args],
                               input=json.dumps(event), env=dict(env, CODEX_THREAD_ID=reader),
                               encoding="utf8", capture_output=True, timeout=8, cwd=ctx.ROOT)
            self.assertEqual(p.returncode, code, p.stderr)
            return p.stdout
        self.message(1)
        self.assertIn("Demo", str(json.loads(execute("hook"))))
        self.assertIn("待查1条", str(json.loads(execute("hook"))))
        self.assertIn("fixture-body", execute("changes", "--mark"))
        self.assertIn("暂无新增", str(json.loads(execute("hook"))))
        self.message(2, text="before-checkpoint")
        self.assertIn("个人进度不变", execute("checkpoint", "--save"))
        self.assertIn("before-checkpoint", execute("changes"))
        self.assertNotIn("待查", execute("checkpoint"))
        self.message(3, text="after-checkpoint")
        (ctx.ROOT / "AGENTS.md").write_text("v2", encoding="utf8")
        summary = execute("checkpoint")
        self.assertIn("待查 1 条", summary)
        self.assertIn("变动 1 项", summary)
        self.assertIn("变动 1 项", execute("docs", "--mark"))
        self.assertIn("变动 1 项", execute("checkpoint"))
        self.assertIn("变动 0 项", execute("docs"))
        self.assertIn("已登记", execute("claim", "app.py"))
        self.assertIn("WARN", execute("claim", "app.py", reader=self.b, code=4))
        execute("release", "app.py")
        execute("claim", "app.py", reader=self.b)
        self.history.unlink()
        self.assertIn("检查不可用", str(json.loads(execute("hook"))))

    def test_failed_shared_checkpoint_is_not_published(self):
        with ctx.local(True) as db, redirect_stdout(io.StringIO()):
            self.assertEqual(ctx.save_checkpoint(db, {self.a, self.b}), 0)
            original = ctx.shared(db)
            self.branch(str(uuid4()), 5)
            self.assertEqual(ctx.save_checkpoint(db, {self.a, self.b}), 1)
            self.assertEqual(ctx.shared(db), original)


if __name__ == "__main__":
    unittest.main(verbosity=2)
