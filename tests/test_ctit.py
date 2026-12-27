import unittest
from unittest.mock import patch

from ctit import main
from testers.analyze import DEFAULT_CLANG_TIDY_BIN, DEFAULT_LOG_DIR
from testers.config import CONFIG_FILE, PROJECTS_DIR
from testers.toolchain import Toolchain


class TestCtitCli(unittest.TestCase):
    def test_help_exits_zero(self):
        with self.assertRaises(SystemExit) as ctx:
            main(["--help"])
        self.assertEqual(ctx.exception.code, 0)

    def test_clone_help(self):
        with self.assertRaises(SystemExit) as ctx:
            main(["clone", "--help"])
        self.assertEqual(ctx.exception.code, 0)

    def test_report_help(self):
        with self.assertRaises(SystemExit) as ctx:
            main(["report", "--help"])
        self.assertEqual(ctx.exception.code, 0)

    def test_analyze_help(self):
        with self.assertRaises(SystemExit) as ctx:
            main(["analyze", "--help"])
        self.assertEqual(ctx.exception.code, 0)

    @patch("ctit.clone_projects")
    def test_clone_calls_clone_projects(self, mock_clone):
        main(["clone", "--work-dir", "/tmp/out", "--config", "custom.json"])
        mock_clone.assert_called_once_with(
            work_dir="/tmp/out", config_path="custom.json"
        )

    def test_configure_help(self):
        with self.assertRaises(SystemExit) as ctx:
            main(["configure", "--help"])
        self.assertEqual(ctx.exception.code, 0)

    @patch("ctit.configure")
    def test_configure_calls_configure(self, mock_configure):
        main(["configure"])
        mock_configure.assert_called_once_with(
            work_dir=PROJECTS_DIR, config_path=CONFIG_FILE, toolchain=None
        )

    @patch("ctit.configure")
    def test_configure_with_args(self, mock_configure):
        main(["configure", "--work-dir", "/tmp/projects", "--config", "custom.json"])
        mock_configure.assert_called_once_with(
            work_dir="/tmp/projects", config_path="custom.json", toolchain=None
        )

    @patch("ctit.analyze")
    def test_analyze_calls_analyze(self, mock_analyze):
        main(["analyze", "--check-name", "bugprone-*"])
        mock_analyze.assert_called_once_with(
            check_name="bugprone-*",
            tidy_config=None,
            clang_tidy_bin=DEFAULT_CLANG_TIDY_BIN,
            run_tidy_script=None,
            work_dir=PROJECTS_DIR,
            log_dir=DEFAULT_LOG_DIR,
            config_path=CONFIG_FILE,
            skip_headers=False,
            profile=False,
            toolchain=None,
            fixits=False,
        )

    @patch("ctit.analyze")
    def test_analyze_with_tidy_config(self, mock_analyze):
        main(
            [
                "analyze",
                "--check-name",
                "readability-*",
                "--tidy-config",
                "VariableCase: camelBack",
            ]
        )
        mock_analyze.assert_called_once_with(
            check_name="readability-*",
            tidy_config="VariableCase: camelBack",
            clang_tidy_bin=DEFAULT_CLANG_TIDY_BIN,
            run_tidy_script=None,
            work_dir=PROJECTS_DIR,
            log_dir=DEFAULT_LOG_DIR,
            config_path=CONFIG_FILE,
            skip_headers=False,
            profile=False,
            toolchain=None,
            fixits=False,
        )

    @patch("ctit.analyze")
    def test_analyze_with_custom_binary(self, mock_analyze):
        main(
            [
                "analyze",
                "--check-name",
                "bugprone-*",
                "--clang-tidy-binary",
                "/usr/bin/clang-tidy-18",
                "--run-tidy-script",
                "/usr/bin/run-clang-tidy-18",
            ]
        )
        mock_analyze.assert_called_once_with(
            check_name="bugprone-*",
            tidy_config=None,
            clang_tidy_bin="/usr/bin/clang-tidy-18",
            run_tidy_script="/usr/bin/run-clang-tidy-18",
            work_dir=PROJECTS_DIR,
            log_dir=DEFAULT_LOG_DIR,
            config_path=CONFIG_FILE,
            skip_headers=False,
            profile=False,
            toolchain=None,
            fixits=False,
        )

    @patch("ctit.generate_report")
    def test_report_calls_generate_report(self, mock_report):
        main(["report", "--log-dir", "/tmp/logs", "--output", "/tmp/out.md"])
        mock_report.assert_called_once_with(
            log_dir="/tmp/logs",
            output="/tmp/out.md",
            baseline_log_dir=None,
            baseline_revision=None,
        )

    @patch("ctit.generate_report")
    def test_report_with_baseline(self, mock_report):
        main(
            [
                "report",
                "--baseline-log-dir",
                "logs/baseline",
                "--baseline-revision",
                "abc123",
            ]
        )
        self.assertEqual(
            mock_report.call_args.kwargs["baseline_log_dir"], "logs/baseline"
        )
        self.assertEqual(mock_report.call_args.kwargs["baseline_revision"], "abc123")

    @patch("ctit.analyze")
    @patch("ctit.load_toolchain")
    def test_analyze_toolchain_log_dir(self, mock_load, mock_analyze):
        toolchain = Toolchain(
            name="libcxx-21",
            stdlib="libc++",
            cc="/usr/bin/clang",
            cxx="/usr/bin/clang++",
            include_dir="/inc",
            library_dir="/lib",
        )
        mock_load.return_value = toolchain
        args = ["analyze", "--check-name", "c", "--toolchain", "p.json"]

        main(args)
        self.assertEqual(
            mock_analyze.call_args.kwargs["log_dir"], f"logs/{toolchain.key}"
        )
        self.assertEqual(mock_analyze.call_args.kwargs["toolchain"], toolchain)

        main([*args, "--log-dir", "logs"])
        self.assertEqual(mock_analyze.call_args.kwargs["log_dir"], "logs")

    def test_invalid_toolchain_exits_nonzero(self):
        with self.assertRaises(SystemExit) as ctx:
            main(["configure", "--toolchain", "/nonexistent/profile.json"])
        self.assertEqual(ctx.exception.code, 1)

    def test_no_subcommand_exits_nonzero(self):
        with self.assertRaises(SystemExit) as ctx:
            main([])
        self.assertNotEqual(ctx.exception.code, 0)


if __name__ == "__main__":
    unittest.main()
