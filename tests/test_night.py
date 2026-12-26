"""Night runs, with fake agent CLIs and made-up budgets. No account, no network, no model."""
import contextlib
import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "plugins", "you-are-here", "skills", "you-are-here", "scripts")
sys.path.insert(0, SCRIPTS)
import night  # noqa: E402
import night_quota as quota  # noqa: E402
import pmap  # noqa: E402
import pmap_night_panel as panel  # noqa: E402

NOW = 1_800_000_000


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def codex_limits(short=40, week=20, credits=False, **extra):
    """What codex answers: percent USED, unlike everything we show."""
    return {"rateLimits": {"primary": {"usedPercent": short, "windowDurationMins": 300, "resetsAt": NOW + 3600},
                           "secondary": {"usedPercent": week, "windowDurationMins": 10080, "resetsAt": NOW + 86400},
                           "credits": None if credits is None else {"hasCredits": credits, "unlimited": False},
                           "planType": "pro", **extra}}


def claude_info(short=0.4, week=0.2, overage="rejected", **extra):
    return {"status": "allowed", "rateLimitType": "five_hour", "overageStatus": overage, "isUsingOverage": False,
            "unifiedWindows": {"five_hour": {"utilization": short, "resetsAt": NOW + 3600},
                               "seven_day": {"utilization": week, "resetsAt": NOW + 86400}}, **extra}


def word(agent, budget, keep=25, keep_week=30):
    return quota.verdict(agent, budget, keep, keep_week, NOW)


class Budget(unittest.TestCase):
    def test_both_providers_read_the_same(self):
        for agent, b in (("codex", quota.codex_budget_from(codex_limits())),
                         ("claude", quota.claude_budget_from(claude_info()))):
            self.assertEqual((b.left("short"), b.left("week"), b.paid), (60, 80, False), agent)
            self.assertEqual(word(agent, b)[0], "go")

    def test_a_weekly_window_in_the_first_slot_is_still_weekly(self):
        b = quota.codex_budget_from({"rateLimits": {"primary": {"usedPercent": 75, "windowDurationMins": 10080},
                                                    "secondary": None, "credits": {"hasCredits": False, "unlimited": False}}})
        self.assertEqual((b.left("short"), b.left("week")), (None, 25))
        self.assertEqual(word("codex", b)[0], "stop")

    def test_paid_usage_on_or_unknown_never_starts(self):
        for b in (quota.codex_budget_from(codex_limits(credits=True)), quota.codex_budget_from(codex_limits(credits=None)),
                  quota.codex_budget_from(codex_limits(planType="enterprise_cbp_usage_based"))):
            self.assertEqual(word("codex", b)[0], "stop")
        for info in (claude_info(overage="allowed"), claude_info(overage="allowed_warning"), claude_info(overage=None),
                     claude_info(isUsingOverage=True)):
            self.assertEqual(word("claude", quota.claude_budget_from(info))[0], "stop")

    def test_both_credit_flags_must_explicitly_rule_out_paid_usage(self):
        for credits in ({}, {"hasCredits": False}, {"unlimited": False},
                        {"hasCredits": False, "unlimited": None}, {"hasCredits": 0, "unlimited": False}):
            with self.subTest(credits=credits):
                limits = codex_limits()
                limits["rateLimits"]["credits"] = credits
                budget = quota.codex_budget_from(limits)
                self.assertIsNone(budget.paid)
                self.assertEqual(word("codex", budget)[0], "stop")
        limits = codex_limits()
        limits["rateLimits"]["credits"] = {"unlimited": True}
        self.assertIs(quota.codex_budget_from(limits).paid, True)

    def test_an_unreadable_budget_never_starts(self):
        api_key = {k: v for k, v in claude_info().items() if k != "unifiedWindows"}
        for b in (quota.claude_budget_from(api_key), quota.claude_budget_from(None), quota.codex_budget_from({}),
                  quota.codex_budget_from({"rateLimits": {"primary": None}}), quota.Budget(error="x")):
            self.assertEqual(word("claude", b)[0], "stop")

    def test_absent_window_is_optional_but_an_unreadable_window_stops(self):
        limits, info = codex_limits(), claude_info()
        limits["rateLimits"]["secondary"] = None
        del info["unifiedWindows"]["seven_day"]
        self.assertEqual(word("codex", quota.codex_budget_from(limits))[0], "go")
        self.assertEqual(word("claude", quota.claude_budget_from(info))[0], "go")
        for value in (None, False, "0"):
            limits["rateLimits"]["secondary"] = {"usedPercent": value, "windowDurationMins": 10080}
            info["unifiedWindows"]["seven_day"] = {"utilization": value}
            self.assertEqual(word("codex", quota.codex_budget_from(limits))[0], "stop")
            self.assertEqual(word("claude", quota.claude_budget_from(info))[0], "stop")

    def test_provider_refusal_without_a_short_window_shortage_stops(self):
        blocked = dict(codex_limits(), ordinaryUsageAllowed=False)
        self.assertEqual(word("codex", quota.codex_budget_from(blocked))[0], "stop")
        self.assertEqual(word("claude", quota.claude_budget_from(claude_info(status="rejected")))[0], "stop")

    def test_the_short_window_waits_and_the_week_stops(self):
        self.assertEqual(word("codex", quota.codex_budget_from(codex_limits(short=75))),
                         ("wait", "25% of the short window is left and 25% is kept for you", NOW + 3600))
        self.assertEqual(word("codex", quota.codex_budget_from(codex_limits(short=99, week=70)))[0], "stop")

    def test_the_agent_gets_no_keys(self):
        env = {"PATH": "/bin", "ANTHROPIC_API_KEY": "x", "OPENAI_API_KEY": "x", "GH_TOKEN": "x", "SSH_AUTH_SOCK": "x",
               "CLAUDE_CODE_USE_BEDROCK": "1", "ANTHROPIC_BASE_URL": "x", "CLAUDE_CODE_OAUTH_TOKEN": "plan"}
        self.assertEqual(quota.clean_env(env), {"PATH": "/bin", "CLAUDE_CODE_OAUTH_TOKEN": "plan", "YAH_BG": "1"})


def project_map():
    return {
        "project": {"name": "lumen", "summary": "notes app"}, "headline": "h",
        "milestones": [{"name": "v1", "status": "current"}],
        "next_step": {"title": "Add the export command", "owner": "agent", "action": "write src/export.py"},
        "remaining": [{"id": "docs", "label": "Document the export format", "status": "not_started"},
                      {"id": "ship", "label": "Merge PR #12", "status": "in_progress"},
                      {"id": "old", "label": "Parser", "status": "done"},
                      {"id": "clock", "label": "Conflict rules", "status": "not_started", "part": "sync"}],
        "chain": {"nodes": [{"id": "schema", "label": "Write the schema", "status": "in_progress"},
                            {"id": "import", "label": "Import command", "status": "not_started"},
                            {"id": "csv", "label": "CSV writer", "status": "not_started", "if": {"decision": "fmt", "option": 1}}],
                  "edges": [{"from": "schema", "to": "import", "kind": "evidence", "why": "reads it"}]},
        "parts": [{"id": "sync", "name": "Sync", "status": "stuck", "waiting_on": "your clock decision", "inferred": True}],
        "decisions": [{"id": "fmt", "question": "Which export format?", "default": "json", "options": ["json", "csv"]}],
    }


class Picking(unittest.TestCase):
    def why(self, answers=(), m=None):
        return {x["id"]: x["why_not"] for x in night.candidates(m or project_map(), list(answers))}

    def test_only_settled_open_agent_work_can_run(self):
        self.assertEqual(pmap.validate(project_map()), [])
        why = self.why()
        self.assertEqual([k for k, v in why.items() if v is None], ["next", "docs", "schema"])
        self.assertIn("stays yours", why["ship"])
        self.assertIn("your clock decision", why["clock"])
        self.assertEqual(why["import"], "waits for: Write the schema")
        self.assertEqual(why["csv"], "waits on your decision: Which export format?")
        self.assertNotIn("old", why)

    def test_the_same_work_under_two_ids_is_one_item_and_obeys_the_chain(self):
        m = project_map()
        m["remaining"] += [{"id": "csv-out", "label": "CSV export", "status": "not_started", "part": "out"},
                           {"id": "imp", "label": "import command", "status": "not_started"}]
        m["parts"].append({"id": "out", "name": "Output", "status": "in_progress", "inferred": True})
        m["chain"]["nodes"][2]["part"] = "out"
        why = self.why(m=m)
        self.assertEqual(why["csv-out"], "waits on your decision: Which export format?")
        self.assertEqual(why["imp"], "waits for: Write the schema")
        self.assertNotIn("import", why)

    def test_an_answer_opens_only_the_branch_it_chose(self):
        answer = {"id": "fmt", "question": "Which export format?"}
        self.assertIsNone(self.why([{**answer, "answer": "CSV"}])["csv"])
        self.assertIn("did not choose", self.why([{**answer, "answer": "json"}])["csv"])

    def test_the_users_own_next_step_does_not_run(self):
        for owner in ("user", None):
            m = project_map()
            m["next_step"]["owner"] = owner
            self.assertIsNotNone(self.why(m=m)["next"])

    def test_next_step_keeps_blockers_from_the_same_work(self):
        for title, other, reason in (("  IMPORT command ", "import", "waits for: Write the schema"),
                                     ("CSV writer", "csv", "waits on your decision"),
                                     ("Conflict rules", "clock", "your clock decision")):
            with self.subTest(title=title):
                m = project_map()
                m["next_step"]["title"] = title
                why = self.why(m=m)
                self.assertNotIn(other, why)
                self.assertIn(reason, why["next"] or "")
        m = project_map()
        m["next_step"]["title"] = "CSV writer"
        self.assertIsNone(self.why([{"id": "fmt", "answer": "csv"}], m)["next"])

    def test_next_id_cannot_hide_a_prerequisite_or_select_an_ambiguous_item(self):
        m = project_map()
        m["chain"]["nodes"][1]["id"] = m["chain"]["edges"][0]["to"] = "next"
        self.assertEqual(pmap.validate(m), [])
        self.assertIn("waits for", self.why(m=m)["next"] or "")
        m["chain"]["nodes"][0]["status"] = "done"
        self.assertIsNotNone(self.why(m=m)["next"])
        m["next_step"]["title"] = m["chain"]["nodes"][1]["label"]
        self.assertIsNone(self.why(m=m)["next"])

    def test_the_prompt_separates_made_and_open_decisions(self):
        job = night.candidates(project_map(), [])[0]
        text = night.prompt_for(job, project_map(), [], False)
        self.assertIn('"decisions_still_open": [\n  "Which export format?"', text)
        text = night.prompt_for(job, project_map(), [{"id": "fmt", "answer": "json"}], True)
        self.assertIn('"answer": "json"', text)
        self.assertIn("cut off", text)


@mock.patch.object(night, "STOP", new_callable=night.threading.Event)
@mock.patch.object(night, "time")
class StartChecks(unittest.TestCase):
    def setUp(self):
        self.args = night.argparse.Namespace(agent="codex", keep=25, keep_week=30, max_minutes=90,
                                             until=pmap.dt.datetime.fromtimestamp(NOW + 60), setup="prepare")
        self.runner = night.Night(".", ".", self.args, "unused")
        self.runner.save = mock.Mock()

    def test_stop_during_a_successful_budget_read(self, clock, stop):
        clock.time.return_value = NOW

        def read():
            stop.set()
            return quota.codex_budget_from(codex_limits())

        self.runner.read = read
        self.assertEqual(self.runner.clear_to_go(), "stopped by hand")

    def test_no_retry_when_claude_reports_paid_usage_without_windows(self, clock, stop):
        clock.time.return_value = NOW
        self.runner.agent = "claude"
        for flags in ({"isUsingOverage": True}, {"overageStatus": "allowed"}, {"overageStatus": "allowed_warning"}):
            first = quota.claude_budget_from({"status": "allowed", **flags})
            reader = mock.Mock(side_effect=[first, quota.claude_budget_from(claude_info())])
            with self.subTest(flags=flags), mock.patch.dict(quota.READERS, {"claude": reader}), \
                    mock.patch.object(stop, "wait", return_value=False) as wait:
                self.assertIn("paid usage", self.runner.clear_to_go() or "")
                reader.assert_called_once()
                wait.assert_not_called()

    def test_usage_reads_and_retries_fit_the_remaining_time(self, clock, stop):
        clock.time.return_value = NOW
        with mock.patch.dict(quota.READERS, {"codex": mock.Mock(return_value=quota.Budget(error="offline"))}), \
                mock.patch.object(stop, "wait") as wait:
            reader = quota.READERS["codex"]
            self.runner.until = pmap.dt.datetime.fromtimestamp(NOW + 2)
            self.runner.read()
            self.assertEqual(reader.call_args[1].get("timeout"), 2)
            wait.assert_not_called()
            reader.reset_mock()
            self.runner.until = self.args.until

            def advance(seconds):
                clock.time.return_value += seconds
                return False

            wait.side_effect = advance
            self.runner.read(NOW + 8)
            self.assertEqual([call[1]["timeout"] for call in reader.call_args_list], [8, 3])
            clock.time.return_value = NOW + 8
            self.runner.read(NOW + 8)
            self.assertEqual(reader.call_count, 2)

    def test_deadline_during_setup_starts_no_agent(self, clock, _stop):
        clock.time.return_value = NOW

        def setup(*args, **kwargs):
            clock.time.return_value = NOW + 60
            return mock.Mock(returncode=0)

        m = project_map()
        with mock.patch.object(night, "Worktree") as tree, mock.patch("builtins.open", mock.mock_open()), \
                mock.patch.object(night.subprocess, "Popen", side_effect=setup) as prepare, \
                mock.patch.object(night, "stop_process"), \
                mock.patch.object(night, "run_agent", side_effect=AssertionError("agent launched after deadline")), \
                contextlib.redirect_stdout(io.StringIO()):
            reason = self.runner.work(night.candidates(m, [])[0], m, [], "base", self.args)
        prepare.assert_called_once()
        tree.return_value.commit.assert_not_called()
        self.assertEqual(reason, "the time you set")
        self.assertEqual(self.runner.result["jobs"][0]["status"], "not_started")

    def test_setup_cleans_up_the_group_even_if_the_shell_has_exited(self, clock, _stop):
        clock.time.return_value = NOW
        for code in (0, 7):
            with self.subTest(code=code), mock.patch("builtins.open", mock.mock_open()), \
                    mock.patch.object(night.subprocess, "Popen") as start, \
                    mock.patch.object(night, "stop_process") as terminate:
                start.return_value.poll.return_value = start.return_value.returncode = code
                self.assertEqual(night.run_setup("prepare", ".", "log", NOW + 60), code == 0)
                terminate.assert_called_once_with(start.return_value)

    def test_hung_setup_is_stopped_at_either_deadline_or_by_hand(self, clock, stop):
        m = project_map()
        for reason in ("stopped by hand", "the time you set", "--max-minutes was up"):
            with self.subTest(reason=reason):
                stop.clear()
                clock.time.return_value = NOW
                self.runner.until = pmap.dt.datetime.fromtimestamp(NOW + 120)
                self.args.max_minutes = 1

                def pending(timeout):
                    if reason == "stopped by hand":
                        stop.set()
                    else:
                        clock.time.return_value += 120 if reason == "the time you set" else 60
                    raise subprocess.TimeoutExpired("prepare", timeout)

                with mock.patch.object(night, "Worktree") as tree, mock.patch("builtins.open", mock.mock_open()), \
                        mock.patch.object(night.subprocess, "Popen") as start, \
                        mock.patch.object(night, "stop_process") as terminate, mock.patch.object(night, "run_agent") as run, \
                        contextlib.redirect_stdout(io.StringIO()):
                    start.return_value.poll.return_value = None
                    start.return_value.wait.side_effect = pending
                    self.runner.work(night.candidates(m, [])[0], m, [], "base", self.args)
                self.assertTrue(start.call_args[1]["start_new_session"])
                terminate.assert_called_once_with(start.return_value)
                run.assert_not_called()
                tree.return_value.commit.assert_not_called()
                self.assertEqual(self.runner.result["jobs"][-1]["note"], reason)


class Report(unittest.TestCase):
    def test_reads_the_last_block_of_either_cli(self):
        text = 'x\n```json\n{"status": "partial", "summary": "a", "checks": "", "questions": ["q", ""]}\n```'
        for message in ({"type": "result", "result": text},
                        {"type": "item.completed", "item": {"type": "agent_message", "text": text}}):
            got = night.closing_report(night.final_text(message))
            self.assertEqual((got["status"], got["questions"]), ("partial", ["q"]))
        self.assertIsNone(night.closing_report("```json\n{\"status\": \"shipped\"}\n```"))
        self.assertIsNone(night.closing_report(None))

    def test_the_page_escapes_what_the_agent_wrote(self):
        with tempfile.TemporaryDirectory() as d:
            job = {"title": "<b>t</b>", "status": "done", "summary": "<script>x</script>", "questions": ["<i>"]}
            pmap.dump_json(os.path.join(d, "night.json"), {"started": pmap.now_iso(), "ended": "x", "stopped": "<u>", "jobs": [job]})
            page = panel.night_section(d, "en")
            for bad in ("<script>", "<b>t", "<i>", "<u>"):
                self.assertNotIn(bad, page)
            pmap.dump_json(os.path.join(d, "night.json"), {"started": "2020-01-01T00:00:00+00:00", "jobs": [job]})
            self.assertEqual(panel.night_section(d, "en"), panel.BEGIN + panel.END)

    @unittest.skipUnless(hasattr(time, "tzset"), "requires a process-local timezone")
    def test_until_uses_the_offset_of_the_local_deadline(self):
        try:
            with mock.patch.dict(os.environ, {"TZ": "America/Los_Angeles"}):
                time.tzset()
                for month, day in ((3, 7), (10, 31), (11, 1)):
                    now = pmap.dt.datetime(2026, month, day, 22).astimezone()
                    until = night.parse_until("07:30", now)
                    self.assertEqual(time.strftime("%H:%M", time.localtime(until.timestamp())), "07:30")
                for start, expected in (("2026-10-31T22:00-07:00", "2026-11-01T01:30-07:00"),
                                        ("2026-11-01T01:45-07:00", "2026-11-01T01:30-08:00"),
                                        ("2026-11-01T01:10-08:00", "2026-11-01T01:30-08:00"),
                                        ("2026-11-01T01:45-08:00", "2026-11-02T01:30-08:00")):
                    with self.subTest(start=start):
                        until = night.parse_until("01:30", pmap.dt.datetime.fromisoformat(start))
                        self.assertEqual(until.isoformat(timespec="minutes"), expected)
                for start in ("2026-03-07T22:00-08:00", "2026-03-08T01:45-08:00"):
                    with self.subTest(start=start), self.assertRaises(night.argparse.ArgumentTypeError):
                        night.parse_until("02:30", pmap.dt.datetime.fromisoformat(start))
        finally:
            time.tzset()

    def test_until_is_the_next_such_time(self):
        now = pmap.dt.datetime(2026, 12, 25, 23, 40).astimezone()
        self.assertEqual(night.parse_until("07:30", now).strftime("%d %H:%M"), "26 07:30")
        self.assertEqual(night.parse_until("23:50", now).strftime("%d %H:%M"), "25 23:50")
        for bad in ("7", "25:00"):
            with self.assertRaises(night.argparse.ArgumentTypeError):
                night.parse_until(bad, now)


# One fake for both CLIs. It takes its budgets from a list, one per question, and acts out what the task needs.
FAKE = r'''
import json, os, sys, time
home = os.environ["FAKE_HOME"]
name = os.path.basename(sys.argv[0])
plan = json.load(open(os.path.join(home, "plan.json")))
def budget():
    path = os.path.join(home, "asked")
    n = int(open(path).read()) if os.path.exists(path) else 0
    open(path, "w").write(str(n + 1))
    return plan["budgets"][min(n, len(plan["budgets"]) - 1)]
def say(x): print(json.dumps(x), flush=True)
def event(b): say({"type": "rate_limit_event", "rate_limit_info": b})
if sys.argv[1] == "app-server":
    for line in sys.stdin:
        m = json.loads(line)
        if m.get("id") == 1:
            say({"id": 1, "result": budget()})
    sys.exit()
if name == "claude" and "ok." in sys.argv[2]:
    event(budget()); say({"type": "result", "result": "ok"}); sys.exit()
with open(os.path.join(home, "calls"), "a") as f:
    f.write(json.dumps({"argv": sys.argv[1:], "cwd": os.getcwd(), "keys": [k for k in os.environ if "API_KEY" in k]}) + "\n")
n = len(open(os.path.join(home, "calls")).readlines()) - 1
act = plan["acts"][min(n, len(plan["acts"]) - 1)]
for path, text in act.get("write", {}).items():
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    open(path, "a").write(text)
if act.get("event"): event(act["event"])
time.sleep(act.get("sleep", 0))
text = "done\n```json\n" + json.dumps(act.get("report") or {}) + "\n```"
say({"type": "result", "result": text} if name == "claude" else {"type": "item.completed", "item": {"type": "agent_message", "text": text}})
sys.exit(act.get("exit", 0))
'''
DONE = {"status": "done", "summary": "Added it.", "checks": "ran 3 tests, all passed", "questions": []}


@unittest.skipIf(os.name == "nt", "night runs need macOS, Linux or WSL2")
class Run(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = os.path.realpath(tmp.name)
        self.repo, self.bin = os.path.join(self.home, "repo"), os.path.join(self.home, "bin")
        os.makedirs(self.bin)
        self.sh("git", "init", "-q", self.repo)
        with open(os.path.join(self.repo, "a.py"), "w") as f:
            f.write("a = 1\n")
        self.sh("git", "-C", self.repo, "add", "-A")
        self.sh("git", "-C", self.repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "first")
        for name in night.AGENTS:
            path = os.path.join(self.bin, name)
            with open(path, "w") as f:
                f.write(f"#!{sys.executable}\n{FAKE}")
            os.chmod(path, os.stat(path).st_mode | stat.S_IEXEC)
        self.d = os.path.join(self.repo, ".project-map")
        env = mock.patch.dict(os.environ, {
            "PATH": self.bin + os.pathsep + os.environ["PATH"], "FAKE_HOME": self.home, "OPENAI_API_KEY": "sk-test",
            "YAH_NOTIFY_LOG": os.path.join(self.home, "notify.log"), "GIT_CONFIG_GLOBAL": os.devnull})
        env.start()
        self.addCleanup(env.stop)
        with contextlib.redirect_stdout(io.StringIO()):
            pmap.collect(self.repo, pmap.out_dir(self.repo, None), True)
            pmap.dump_json(os.path.join(self.d, "map.json"), project_map())
            pmap.render(self.repo, self.d)
        night.STOP.clear()

    def sh(self, *cmd):
        return subprocess.run(cmd, check=True, stdout=subprocess.PIPE).stdout.decode().strip()

    def night(self, budgets, acts, *args, agent="codex", do=("next",), until=None, checks=60):
        with open(os.path.join(self.home, "plan.json"), "w") as f:
            json.dump({"budgets": budgets, "acts": acts}, f)
        until = until or (pmap.dt.datetime.now() + pmap.dt.timedelta(hours=2)).strftime("%H:%M")
        argv = ["night", "run", self.repo, "--agent", agent, "--until", until, *args]
        for item in do:
            argv += ["--do", item]
        out = io.StringIO()
        with mock.patch.object(sys, "argv", argv), mock.patch.dict(night.CHECK_SECONDS, {agent: checks}), \
                mock.patch.object(night.signal, "signal"), contextlib.redirect_stdout(out):
            try:
                night.main()
                self.exit = 0
            except SystemExit as e:
                self.exit = e.code
        self.out = out.getvalue()
        result = pmap.load_json(os.path.join(self.d, "night.json"))
        return result

    def calls(self):
        path = os.path.join(self.home, "calls")
        return [json.loads(x) for x in read(path).splitlines()] if os.path.exists(path) else []

    def test_a_night_leaves_a_branch_and_a_panel_and_touches_nothing_else(self):
        for agent, budget in (("codex", codex_limits()), ("claude", claude_info())):
            with self.subTest(agent):
                before = self.sh("git", "-C", self.repo, "for-each-ref", "refs/heads/m*"), self.sh("git", "-C", self.repo, "rev-parse", "HEAD")
                result = self.night([budget], [{"write": {"src/export.py": "x = 1\n"}, "report": DONE}], agent=agent)
                job = result["jobs"][0]
                self.assertEqual((job["status"], job["files"], job["added"]), ("done", 1, 1))
                self.assertEqual(self.sh("git", "-C", self.repo, "show", job["branch"] + ":src/export.py"), "x = 1")
                after = self.sh("git", "-C", self.repo, "for-each-ref", "refs/heads/m*"), self.sh("git", "-C", self.repo, "rev-parse", "HEAD")
                self.assertEqual(before, after)
                self.assertEqual(self.sh("git", "-C", self.repo, "status", "--porcelain"), "")
                self.assertFalse(os.path.exists(os.path.join(self.repo, "src")))
                page = read(os.path.join(self.d, "index.html"))
                self.assertIn("Added it.", page)
                self.assertIn(job["branch"], page)
                self.assertEqual(result["budget"]["before"]["windows"][0]["left"], 60)
                if agent == "codex":
                    self.assertEqual(result["budget"]["after"]["windows"][0]["left"], 60)
                else:
                    self.assertNotIn("after", result["budget"])
                    self.assertIn(panel.TEXT["zh"]["unmeasured"], page)
        for call in self.calls():
            self.assertEqual(call["keys"], [])

    def test_distinct_non_ascii_and_dotted_ids_get_separate_branches_and_folders(self):
        m = project_map()
        ids = ("导入", "导出", "api.lock", "api..test")
        m["remaining"] = [{"id": k, "label": "补" + k, "status": "not_started"} for k in ids]
        pmap.dump_json(os.path.join(self.d, "map.json"), m)
        result = self.night([codex_limits()], [{"report": DONE}], do=ids)
        self.assertEqual([j["status"] for j in result["jobs"]], ["done"] * len(ids))
        for key in ("branch", "folder"):
            self.assertEqual(len({j[key] for j in result["jobs"]}), len(ids))

    def test_quick_codex_job_gets_a_distinct_end_reading(self):
        result = self.night([codex_limits(), codex_limits(short=53)], [{"report": DONE}])
        self.assertEqual(result["budget"]["after"]["windows"][0]["left"], 47)
        self.assertIn("60% → 47%", read(os.path.join(self.d, "index.html")))

    def test_failed_final_read_does_not_reuse_start_of_job(self):
        result = self.night([codex_limits(), {}], [{"report": DONE}])
        self.assertEqual(result["jobs"][0]["status"], "done")
        self.assertNotIn("after", result["budget"])
        self.assertNotIn("60% → 60%", read(os.path.join(self.d, "index.html")))

    def test_no_item_time_starts_neither_setup_nor_a_budget_probe(self):
        self.assertIsNone(self.night([codex_limits()], [{"report": DONE}], "--max-minutes", "0", "--setup", "exit 0"))
        self.assertIn("--max-minutes", self.exit)
        self.assertFalse(os.path.exists(os.path.join(self.home, "asked")))

    def test_setup_cannot_bypass_a_change_in_codex_credits(self):
        result = self.night([codex_limits(), codex_limits(credits=True)], [{"report": DONE}], "--setup", "exit 0")
        self.assertIn("paid usage", result["stopped"])
        self.assertEqual(result["jobs"][0]["status"], "not_started")
        self.assertEqual(self.calls(), [])

    def test_setup_and_finish_do_not_add_paid_claude_probes(self):
        result = self.night([claude_info()], [{"report": DONE}], "--setup", "exit 0", agent="claude")
        self.assertEqual(result["jobs"][0]["status"], "done")
        self.assertEqual(read(os.path.join(self.home, "asked")), "1")
        self.assertNotIn("after", result["budget"])

    def test_paid_claude_still_stops_before_setup(self):
        result = self.night([claude_info(overage="allowed")], [{"report": DONE}], "--setup", "exit 0", agent="claude")
        self.assertIn("paid usage", result["stopped"])
        self.assertNotIn("folder", result["jobs"][0])
        self.assertEqual(self.calls(), [])

    def test_another_map_writer_prevents_a_second_start(self):
        with pmap.locked(self.d):
            self.assertIsNone(self.night([codex_limits()], [{"report": DONE}]))
            self.assertIn("another run", self.exit)
            self.assertEqual(self.calls(), [])

    def test_finish_defers_the_panel_update_while_the_map_is_locked(self):
        previous = read(os.path.join(self.d, "index.html"))
        with contextlib.ExitStack() as locks:
            def finish(*args):
                locks.enter_context(pmap.locked(self.d))
                return "ended", DONE, None
            with mock.patch.object(night, "run_agent", side_effect=finish):
                result = self.night([codex_limits()], [{"report": DONE}])
        self.assertTrue(result["ended"])
        self.assertEqual(read(os.path.join(self.d, "index.html")), previous)

    def test_the_sandbox_flags_are_always_there(self):
        self.night([codex_limits()], [{"report": DONE}])
        self.night([claude_info()], [{"report": DONE}], agent="claude")
        codex, claude = (c["argv"] for c in self.calls())
        self.assertEqual(codex[codex.index("-s") + 1], "workspace-write")
        self.assertIn("sandbox_workspace_write.network_access=false", codex)
        self.assertIn("--ignore-user-config", codex)
        sandbox = json.loads(claude[claude.index("--settings") + 1])["sandbox"]
        self.assertTrue(sandbox["enabled"] and sandbox["failIfUnavailable"] and sandbox["network"]["strictAllowlist"])
        self.assertFalse(sandbox["allowUnsandboxedCommands"])
        self.assertEqual(sandbox["filesystem"]["denyWrite"], [os.path.join(self.repo, ".git")])
        self.assertNotIn("WebFetch", claude[claude.index("--tools") + 1])

    def test_paid_usage_stops_the_night_before_any_work(self):
        for agent, budget in (("codex", codex_limits(credits=True)), ("claude", claude_info(overage="allowed"))):
            result = self.night([budget], [{"report": DONE}], agent=agent)
            self.assertIn("paid usage", result["stopped"])
            self.assertEqual((self.exit, result["jobs"][0]["status"], self.calls()), (1, "not_started", []))
        self.assertEqual(self.sh("git", "-C", self.repo, "branch", "--list", "yah-night/*"), "")

    def test_reaching_the_kept_part_stops_a_running_agent_and_saves_its_work(self):
        result = self.night([codex_limits(), codex_limits(week=71)],
                            [{"write": {"half.py": "1\n"}, "sleep": 60, "report": DONE}], checks=1)
        job = result["jobs"][0]
        self.assertEqual((job["status"], job["files"]), ("unfinished", 1))
        self.assertIn("29% of the week", result["stopped"])

    def test_an_unreadable_live_window_stops_without_another_claude_probe(self):
        event = claude_info(week=None)
        result = self.night([claude_info()], [{"event": event}, {"report": DONE}], agent="claude")
        self.assertIn("seven_day", result["stopped"])
        self.assertEqual(read(os.path.join(self.home, "asked")), "1")
        self.assertEqual(len(self.calls()), 1)
        self.assertEqual(result["jobs"][0]["status"], "unfinished")

    def test_paid_usage_in_the_agents_own_stream_stops_it(self):
        result = self.night([claude_info(), claude_info(overage="allowed")],
                            [{"event": {"status": "allowed", "isUsingOverage": True}, "sleep": 60}], agent="claude")
        self.assertIn("paid usage", result["stopped"])
        # an event without the windows is only part of the picture and must not stop anything
        os.remove(os.path.join(self.home, "asked"))
        result = self.night([claude_info()], [{"event": {"status": "allowed"}, "report": DONE}], agent="claude")
        self.assertEqual(result["jobs"][0]["status"], "done")

    def test_waits_for_the_short_window_and_carries_on_in_the_same_branch(self):
        soon = codex_limits(short=90)
        soon["rateLimits"]["primary"]["resetsAt"] = time.time() + 600
        real, waited = night.STOP.wait, []
        with mock.patch.object(night.STOP, "wait", lambda s: waited.append(s) or real(0)):
            result = self.night([codex_limits(), soon, soon, codex_limits(short=5)],
                                [{"write": {"one.py": "1\n"}, "sleep": 60}, {"write": {"two.py": "2\n"}, "report": DONE}], checks=1)
        job = result["jobs"][0]
        self.assertEqual((job["status"], job["files"], len(result["jobs"])), ("done", 2, 1))
        self.assertTrue(600 < waited[0] < 670, waited)
        self.assertIn("cut off", self.calls()[1]["argv"][-1])

    def test_a_planted_repository_or_git_pointer_is_not_committed(self):
        for write in ({"lib/.git/config": "[core]\n fsmonitor = touch /tmp/pwned\n"}, {".git": "gitdir: /elsewhere\n"}):
            result = self.night([codex_limits()], [{"write": write, "report": DONE}])
            job = result["jobs"][0]
            self.assertEqual((job["status"], job["files"]), ("failed", 0))
            self.assertIn("not committed", job["note"])

    def test_two_failures_in_a_row_end_the_night(self):
        result = self.night([codex_limits()], [{"exit": 3}], do=("next", "docs", "schema"))
        self.assertEqual([j["status"] for j in result["jobs"]], ["failed", "failed", "not_started"])
        self.assertEqual(result["stopped"], "two items in a row failed")

    def test_stopping_by_hand_saves_and_starts_nothing_more(self):
        timer = night.threading.Timer(2, night.STOP.set)
        timer.start()
        self.addCleanup(timer.cancel)
        result = self.night([codex_limits()], [{"write": {"half.py": "1\n"}, "sleep": 60}], do=("next", "docs"))
        self.assertEqual([j["status"] for j in result["jobs"]], ["unfinished", "not_started"])
        self.assertEqual((result["stopped"], result["jobs"][0]["files"]), ("stopped by hand", 1))
        self.assertTrue(result["ended"])

    def test_refuses_items_that_cannot_run_and_a_second_night(self):
        self.night([codex_limits()], [{"report": DONE}], do=("ship",))
        self.assertIn("stays yours", self.exit)
        self.night([codex_limits()], [{"report": DONE}], do=("nope",))
        self.assertIn("no open item", self.exit)
        pmap.dump_json(os.path.join(self.d, "night.json"), {"pid": os.getpid(), "ended": None})
        self.night([codex_limits()], [{"report": DONE}])
        self.assertIn("another night run", self.exit)
        self.assertEqual(self.calls(), [])

    def test_a_failed_setup_command_starts_no_agent(self):
        result = self.night([codex_limits()], [{"report": DONE}], "--setup", "exit 4")
        self.assertIn("--setup", result["jobs"][0]["note"])
        self.assertEqual(self.calls(), [])

    def test_the_users_new_answers_stay_pending_after_a_night(self):
        state = pmap.load_json(os.path.join(self.d, "state.json"))
        self.night([codex_limits()], [{"report": DONE}])
        self.assertEqual(pmap.load_json(os.path.join(self.d, "state.json")), state)
        with contextlib.redirect_stdout(io.StringIO()):
            pmap.render(self.repo, self.d)  # and an ordinary render keeps the panel
        self.assertIn("night-panel", read(os.path.join(self.d, "index.html")))


if __name__ == "__main__":
    unittest.main()
