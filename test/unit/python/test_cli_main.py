"""Tests for CLI main execution flows and helper functions."""

from __future__ import annotations

import logging
from unittest.mock import MagicMock, patch

from agronomist.cli import _categorize, _collect_updates, _print_category_summary, main
from agronomist.config import Blacklist, CategoryRule, Config
from agronomist.exceptions import AuthenticationError, ConfigError, ResolverError
from agronomist.models import SourceRef, UpdateEntry


def _mk_source(
    *,
    repo: str,
    repo_url: str,
    repo_host: str,
    ref: str,
    file_path: str = "main.tf",
    module: str | None = None,
) -> SourceRef:
    raw = f"git::{repo_url}?ref={ref}"
    return SourceRef(
        file_path=file_path,
        raw=raw,
        repo=repo,
        repo_url=repo_url,
        repo_host=repo_host,
        ref=ref,
        module=module,
    )


class TestCliHelpers:
    def test_categorize_by_repo(self):
        rules = [
            CategoryRule(
                name="aws",
                repo_patterns=["terraform-aws-modules/*"],
                module_patterns=[],
            )
        ]
        result = _categorize(rules, "terraform-aws-modules/vpc", None)
        assert result == "aws"

    def test_categorize_by_module(self):
        rules = [
            CategoryRule(
                name="network",
                repo_patterns=[],
                module_patterns=["modules/vpc*"],
            )
        ]
        result = _categorize(rules, "org/repo", "modules/vpc")
        assert result == "network"

    def test_categorize_uncategorized_when_rules_exist(self):
        rules = [CategoryRule(name="x", repo_patterns=["no-match/*"], module_patterns=[])]
        result = _categorize(rules, "org/repo", "module")
        assert result == "uncategorized"

    def test_collect_updates_skips_when_latest_equal(self):
        source = _mk_source(
            repo="org/repo",
            repo_url="https://github.com/org/repo.git",
            repo_host="github.com",
            ref="v1.0.0",
        )

        updates, failures = _collect_updates(lambda _s: "v1.0.0", [source], [])
        assert updates == []
        assert failures == {}

    def test_collect_updates_deduplicates_latest_lookup_by_repo(self):
        source1 = _mk_source(
            repo="org/repo",
            repo_url="https://github.com/org/repo.git",
            repo_host="github.com",
            ref="v1.0.0",
            file_path="a.tf",
        )
        source2 = _mk_source(
            repo="org/repo",
            repo_url="https://github.com/org/repo.git",
            repo_host="github.com",
            ref="v1.1.0",
            file_path="b.tf",
        )

        calls: list[str] = []

        def latest_ref_fn(_s: SourceRef) -> str | None:
            calls.append("called")
            return "v2.0.0"

        updates, failures = _collect_updates(latest_ref_fn, [source1, source2], [])
        assert len(calls) == 1
        assert len(updates) == 2
        assert updates[0].module == "root@a.tf"
        assert updates[1].module == "root@b.tf"
        assert failures == {}

    def test_collect_updates_applies_category(self):
        source = _mk_source(
            repo="terraform-aws-modules/vpc",
            repo_url="https://github.com/terraform-aws-modules/vpc.git",
            repo_host="github.com",
            ref="v1.0.0",
            module="modules/vpc",
        )
        rules = [
            CategoryRule(name="aws", repo_patterns=["terraform-aws-modules/*"], module_patterns=[])
        ]

        updates, failures = _collect_updates(lambda _s: "v2.0.0", [source], rules)
        assert updates[0].category == "aws"
        assert failures == {}

    def test_print_category_summary_with_updates(self, capsys):
        _print_category_summary(
            [
                UpdateEntry(
                    repo="org/a",
                    repo_host="github.com",
                    repo_url="u",
                    module="m1",
                    base_module=None,
                    file="a.tf",
                    current_ref="v1",
                    latest_ref="v2",
                    strategy="latest",
                    category="network",
                ),
                UpdateEntry(
                    repo="org/b",
                    repo_host="github.com",
                    repo_url="u",
                    module="m2",
                    base_module=None,
                    file="b.tf",
                    current_ref="v1",
                    latest_ref="v2",
                    strategy="latest",
                    category="network",
                ),
                UpdateEntry(
                    repo="org/c",
                    repo_host="github.com",
                    repo_url="u",
                    module="m3",
                    base_module=None,
                    file="c.tf",
                    current_ref="v1",
                    latest_ref="v2",
                    strategy="latest",
                    category="security",
                ),
            ]
        )
        out = capsys.readouterr().out
        assert "Updates by category:" in out
        assert "network: 2" in out
        assert "security: 1" in out

    def test_print_category_summary_no_updates(self, capsys):
        _print_category_summary([])
        out = capsys.readouterr().out
        assert out == ""


class TestCliErrorHandling:
    def _config(self) -> Config:
        return Config(categories=[], blacklist=Blacklist(repos=[], modules=[], files=[]))

    def test_main_config_error_returns_one_with_clean_message(self, caplog):
        with patch("agronomist.cli.load_config", side_effect=ConfigError("bad config")):
            result = main(["report"])

        assert result == 1
        assert "Configuration error: bad config" in caplog.text
        assert "Traceback (most recent call last)" not in caplog.text

    def test_main_agronomist_error_returns_one_with_clean_message(self, caplog):
        with (
            patch("agronomist.cli.load_config", return_value=self._config()),
            patch(
                "agronomist.cli.scan_sources",
                side_effect=ResolverError("scan failed"),
            ),
        ):
            result = main(["report"])

        assert result == 1
        assert "Error: scan failed" in caplog.text
        assert "Traceback (most recent call last)" not in caplog.text

    def test_main_unexpected_error_hides_traceback_without_verbose(self, caplog):
        with patch("agronomist.cli.load_config", side_effect=RuntimeError("boom")):
            result = main(["report"])

        assert result == 1
        assert "Unexpected error: boom" in caplog.text
        assert "Traceback (most recent call last)" not in caplog.text

    def test_main_unexpected_error_shows_traceback_with_verbose(self, caplog):
        caplog.set_level(logging.DEBUG, logger="agronomist.cli")

        with patch("agronomist.cli.load_config", side_effect=RuntimeError("boom")):
            result = main(["report", "--verbose"])

        assert result == 1
        assert "Unexpected error: boom" in caplog.text
        assert "Traceback (most recent call last)" in caplog.text


class TestCliMain:
    def _config(self) -> Config:
        return Config(categories=[], blacklist=Blacklist(repos=[], modules=[], files=[]))

    @patch("agronomist.cli.apply_updates")
    @patch("agronomist.cli.write_markdown")
    @patch("agronomist.cli.write_report")
    @patch("agronomist.cli.build_report")
    @patch("agronomist.cli.GitClient")
    @patch("agronomist.cli.GitLabClient")
    @patch("agronomist.cli.GitHubClient")
    @patch("agronomist.cli.scan_sources")
    @patch("agronomist.cli.load_config")
    def test_main_report_no_updates(
        self,
        mock_load_config,
        mock_scan_sources,
        _mock_gh_cls,
        _mock_gl_cls,
        _mock_git_cls,
        mock_build_report,
        mock_write_report,
        mock_write_markdown,
        mock_apply_updates,
        capsys,
    ):
        mock_load_config.return_value = self._config()
        mock_scan_sources.return_value = []

        result = main(["report"])

        assert result == 0
        assert "No updates found." in capsys.readouterr().out
        mock_build_report.assert_not_called()
        mock_write_report.assert_not_called()
        mock_write_markdown.assert_not_called()
        mock_apply_updates.assert_not_called()

    @patch("agronomist.cli.GitClient")
    @patch("agronomist.cli.GitLabClient")
    @patch("agronomist.cli.GitHubClient")
    @patch("agronomist.cli.scan_sources")
    @patch("agronomist.cli.load_config")
    def test_main_validate_token_github_fail(
        self,
        mock_load_config,
        mock_scan_sources,
        mock_gh_cls,
        _mock_gl_cls,
        _mock_git_cls,
        caplog,
    ):
        mock_load_config.return_value = self._config()
        mock_scan_sources.return_value = []

        gh_client = MagicMock()
        gh_client.validate_token.side_effect = AuthenticationError(
            "GitHub token invalid or expired"
        )
        mock_gh_cls.return_value = gh_client

        result = main(["report", "--validate-token", "--github-token", "bad"])

        assert result == 1
        gh_client.validate_token.assert_called_once()
        assert "GitHub token invalid or expired" in caplog.text

    @patch("agronomist.cli.GitClient")
    @patch("agronomist.cli.GitLabClient")
    @patch("agronomist.cli.GitHubClient")
    @patch("agronomist.cli.scan_sources")
    @patch("agronomist.cli.load_config")
    def test_main_validate_token_gitlab_fail(
        self,
        mock_load_config,
        mock_scan_sources,
        mock_gh_cls,
        mock_gl_cls,
        _mock_git_cls,
    ):
        mock_load_config.return_value = self._config()
        mock_scan_sources.return_value = []

        gh_client = MagicMock()
        gh_client.validate_token.return_value = True
        gl_client = MagicMock()
        gl_client.validate_token.side_effect = AuthenticationError(
            "GitLab token invalid or expired"
        )
        mock_gh_cls.return_value = gh_client
        mock_gl_cls.return_value = gl_client

        result = main(
            [
                "report",
                "--validate-token",
                "--github-token",
                "ok",
                "--gitlab-token",
                "bad",
            ]
        )

        assert result == 1
        gh_client.validate_token.assert_called_once()
        gl_client.validate_token.assert_called_once()

    @patch("agronomist.cli.apply_updates")
    @patch("agronomist.cli.write_markdown")
    @patch("agronomist.cli.write_report")
    @patch("agronomist.cli.build_report")
    @patch("agronomist.cli.GitClient")
    @patch("agronomist.cli.GitLabClient")
    @patch("agronomist.cli.GitHubClient")
    @patch("agronomist.cli.scan_sources")
    @patch("agronomist.cli.load_config")
    def test_main_update_with_markdown_and_touched_files(
        self,
        mock_load_config,
        mock_scan_sources,
        mock_gh_cls,
        mock_gl_cls,
        mock_git_cls,
        mock_build_report,
        mock_write_report,
        mock_write_markdown,
        mock_apply_updates,
        capsys,
    ):
        mock_load_config.return_value = self._config()
        source = _mk_source(
            repo="org/repo",
            repo_url="https://github.com/org/repo.git",
            repo_host="github.com",
            ref="v1.0.0",
            file_path="main.tf",
        )
        mock_scan_sources.return_value = [source]

        gh_client = MagicMock()
        gh_client.latest_ref.return_value = "v2.0.0"
        mock_gh_cls.return_value = gh_client

        gl_client = MagicMock()
        mock_gl_cls.return_value = gl_client
        mock_gl_cls.detect_gitlab_host.return_value = None

        git_client = MagicMock()
        mock_git_cls.return_value = git_client

        mock_build_report.return_value = {"updates": ["x"]}
        mock_apply_updates.return_value = ["main.tf"]

        result = main(["update", "--resolver", "github", "--markdown", "report.md"])

        assert result == 0
        mock_build_report.assert_called_once()
        mock_write_report.assert_not_called()
        mock_write_markdown.assert_called_once()
        mock_apply_updates.assert_called_once()
        out = capsys.readouterr().out
        assert "Markdown report written to report.md." in out
        assert "Updated 1 file(s)." in out

    @patch("agronomist.cli.apply_updates")
    @patch("agronomist.cli.write_report")
    @patch("agronomist.cli.build_report")
    @patch("agronomist.cli.GitClient")
    @patch("agronomist.cli.GitLabClient")
    @patch("agronomist.cli.GitHubClient")
    @patch("agronomist.cli.scan_sources")
    @patch("agronomist.cli.load_config")
    def test_main_update_no_outputs_requested(
        self,
        mock_load_config,
        mock_scan_sources,
        mock_gh_cls,
        mock_gl_cls,
        mock_git_cls,
        mock_build_report,
        mock_write_report,
        mock_apply_updates,
        capsys,
    ):
        mock_load_config.return_value = self._config()
        source = _mk_source(
            repo="org/repo",
            repo_url="https://gitlab.com/org/repo.git",
            repo_host="gitlab.com",
            ref="v1.0.0",
            file_path="main.tf",
        )
        mock_scan_sources.return_value = [source]

        gh_client = MagicMock()
        mock_gh_cls.return_value = gh_client

        gl_client = MagicMock()
        gl_client.latest_ref.return_value = "v2.0.0"
        mock_gl_cls.return_value = gl_client
        mock_gl_cls.detect_gitlab_host.return_value = "gitlab.com"

        git_client = MagicMock()
        mock_git_cls.return_value = git_client

        mock_apply_updates.return_value = []

        result = main(["update", "--resolver", "auto"])

        assert result == 0
        mock_build_report.assert_not_called()
        mock_write_report.assert_not_called()
        mock_apply_updates.assert_called_once()
        out = capsys.readouterr().out
        assert "No updates applied." in out

    @patch("agronomist.cli.GitClient")
    @patch("agronomist.cli.GitLabClient")
    @patch("agronomist.cli.GitHubClient")
    @patch("agronomist.cli.scan_sources")
    @patch("agronomist.cli.load_config")
    def test_main_resolver_github_falls_back_to_git_for_non_github_host(
        self,
        mock_load_config,
        mock_scan_sources,
        mock_gh_cls,
        mock_gl_cls,
        mock_git_cls,
    ):
        mock_load_config.return_value = self._config()
        source = _mk_source(
            repo="org/repo",
            repo_url="https://gitlab.example.com/org/repo.git",
            repo_host="gitlab.example.com",
            ref="v1.0.0",
        )
        mock_scan_sources.return_value = [source]

        gh_client = MagicMock()
        gh_client.latest_ref.return_value = None
        mock_gh_cls.return_value = gh_client

        gl_client = MagicMock()
        mock_gl_cls.return_value = gl_client
        mock_gl_cls.detect_gitlab_host.return_value = "gitlab.example.com"

        git_client = MagicMock()
        git_client.latest_ref.return_value = "v2.0.0"
        mock_git_cls.return_value = git_client

        result = main(["report", "--resolver", "github"])

        assert result == 0
        git_client.latest_ref.assert_called_once()

    @patch("agronomist.cli.GitClient")
    @patch("agronomist.cli.GitLabClient")
    @patch("agronomist.cli.GitHubClient")
    @patch("agronomist.cli.scan_sources")
    @patch("agronomist.cli.load_config")
    def test_main_resolver_auto_falls_back_to_git_when_no_api_ref(
        self,
        mock_load_config,
        mock_scan_sources,
        mock_gh_cls,
        mock_gl_cls,
        mock_git_cls,
    ):
        mock_load_config.return_value = self._config()
        source = _mk_source(
            repo="org/repo",
            repo_url="https://github.com/org/repo.git",
            repo_host="github.com",
            ref="v1.0.0",
        )
        mock_scan_sources.return_value = [source]

        gh_client = MagicMock()
        gh_client.latest_ref.return_value = None
        mock_gh_cls.return_value = gh_client

        gl_client = MagicMock()
        mock_gl_cls.return_value = gl_client
        mock_gl_cls.detect_gitlab_host.return_value = None

        git_client = MagicMock()
        git_client.latest_ref.return_value = "v2.0.0"
        mock_git_cls.return_value = git_client

        result = main(["report", "--resolver", "auto"])

        assert result == 0
        gh_client.latest_ref.assert_called_once()
        git_client.latest_ref.assert_called_once()

    def test_collect_updates_handles_resolver_exception(self, caplog):
        """Resolution exceptions are collected and logged with repo and reason."""
        source = _mk_source(
            repo="org/repo",
            repo_url="https://github.com/org/repo.git",
            repo_host="github.com",
            ref="v1.0.0",
        )

        def exploding_fn(_s: SourceRef) -> str | None:
            raise RuntimeError("API timeout")

        updates, failures = _collect_updates(exploding_fn, [source], [])
        assert updates == []
        assert failures == {"org/repo": "API timeout"}
        assert "Failed to resolve latest ref for org/repo: API timeout" in caplog.text

    @patch("agronomist.cli.GitClient")
    @patch("agronomist.cli.GitLabClient")
    @patch("agronomist.cli.GitHubClient")
    @patch("agronomist.cli.scan_sources")
    @patch("agronomist.cli.load_config")
    def test_main_api_failure_falls_back_to_git(
        self,
        mock_load_config,
        mock_scan_sources,
        mock_gh_cls,
        mock_gl_cls,
        mock_git_cls,
        caplog,
    ):
        mock_load_config.return_value = self._config()
        source = _mk_source(
            repo="org/repo",
            repo_url="https://github.com/org/repo.git",
            repo_host="github.com",
            ref="v1.0.0",
        )
        mock_scan_sources.return_value = [source]

        gh_client = MagicMock()
        gh_client.latest_ref.side_effect = AuthenticationError("GitHub token invalid")
        mock_gh_cls.return_value = gh_client

        gl_client = MagicMock()
        mock_gl_cls.return_value = gl_client
        mock_gl_cls.detect_gitlab_host.return_value = None

        git_client = MagicMock()
        git_client.latest_ref.return_value = "v2.0.0"
        mock_git_cls.return_value = git_client

        result = main(["report", "--resolver", "auto"])

        assert result == 0
        assert "API resolution failed for org/repo" in caplog.text
        assert "falling back to git" in caplog.text
        assert "GitHub token invalid" in caplog.text

    @patch("agronomist.cli.GitClient")
    @patch("agronomist.cli.scan_sources")
    @patch("agronomist.cli.load_config")
    def test_main_partial_resolution_failure_returns_one(
        self,
        mock_load_config,
        mock_scan_sources,
        mock_git_cls,
        caplog,
    ):
        mock_load_config.return_value = self._config()
        good = _mk_source(
            repo="org/good",
            repo_url="https://github.com/org/good.git",
            repo_host="github.com",
            ref="v1.0.0",
            file_path="good.tf",
        )
        broken = _mk_source(
            repo="org/broken",
            repo_url="https://github.com/org/broken.git",
            repo_host="github.com",
            ref="v1.0.0",
            file_path="broken.tf",
        )
        mock_scan_sources.return_value = [good, broken]

        git_client = MagicMock()

        def latest_ref(repo_url: str) -> str:
            if "/broken.git" in repo_url:
                raise ResolverError("repository not found")
            return "v2.0.0"

        git_client.latest_ref.side_effect = latest_ref
        mock_git_cls.return_value = git_client

        result = main(["report"])

        assert result == 1
        assert "Failed to resolve latest ref for org/broken: repository not found" in caplog.text
        assert "Failed to resolve 1 of 2 repositories: org/broken" in caplog.text

    @patch("agronomist.cli.GitClient")
    @patch("agronomist.cli.GitLabClient")
    @patch("agronomist.cli.GitHubClient")
    @patch("agronomist.cli.scan_sources")
    @patch("agronomist.cli.load_config")
    def test_main_validate_token_no_token_provided(
        self,
        mock_load_config,
        mock_scan_sources,
        mock_gh_cls,
        mock_gl_cls,
        _mock_git_cls,
        capsys,
    ):
        """Test --validate-token with no token skips validation."""
        mock_load_config.return_value = self._config()
        mock_scan_sources.return_value = []

        gh_client = MagicMock()
        mock_gh_cls.return_value = gh_client
        gl_client = MagicMock()
        mock_gl_cls.return_value = gl_client

        result = main(["report", "--validate-token"])

        assert result == 0
        gh_client.validate_token.assert_not_called()
        gl_client.validate_token.assert_not_called()
        out = capsys.readouterr().out
        assert "No token provided" in out

    @patch("agronomist.cli.GitClient")
    @patch("agronomist.cli.GitLabClient")
    @patch("agronomist.cli.GitHubClient")
    @patch("agronomist.cli.scan_sources")
    @patch("agronomist.cli.load_config")
    def test_main_custom_timeout_and_workers(
        self,
        mock_load_config,
        mock_scan_sources,
        mock_gh_cls,
        mock_gl_cls,
        mock_git_cls,
    ):
        """Test that --timeout and --workers are passed correctly."""
        mock_load_config.return_value = self._config()
        mock_scan_sources.return_value = []

        result = main(["report", "--timeout", "60", "--workers", "5"])

        assert result == 0
        mock_gh_cls.assert_called_once()
        call_kwargs = mock_gh_cls.call_args
        assert call_kwargs[1]["timeout"] == 60

    @patch("agronomist.cli.GitClient")
    @patch("agronomist.cli.GitLabClient")
    @patch("agronomist.cli.GitHubClient")
    @patch("agronomist.cli.scan_sources")
    @patch("agronomist.cli.load_config")
    def test_main_resolver_auto_gitlab_returns_none_falls_back_to_git(
        self,
        mock_load_config,
        mock_scan_sources,
        mock_gh_cls,
        mock_gl_cls,
        mock_git_cls,
    ):
        """Test auto resolver falls back to git when GitLab returns None."""
        mock_load_config.return_value = self._config()
        source = _mk_source(
            repo="org/repo",
            repo_url="https://gitlab.com/org/repo.git",
            repo_host="gitlab.com",
            ref="v1.0.0",
        )
        mock_scan_sources.return_value = [source]

        gh_client = MagicMock()
        mock_gh_cls.return_value = gh_client

        gl_client = MagicMock()
        gl_client.latest_ref.return_value = None
        mock_gl_cls.return_value = gl_client
        mock_gl_cls.detect_gitlab_host.return_value = "gitlab.com"

        git_client = MagicMock()
        git_client.latest_ref.return_value = "v3.0.0"
        mock_git_cls.return_value = git_client

        result = main(["report", "--resolver", "auto"])

        assert result == 0
        gl_client.latest_ref.assert_called_once()
        git_client.latest_ref.assert_called_once()


class TestCliBitbucket:
    """Test Bitbucket integration in CLI."""

    def _config(self):
        return Config(categories=[], blacklist=Blacklist(repos=[], modules=[], files=[]))

    @patch("agronomist.cli.GitClient")
    @patch("agronomist.cli.BitbucketClient")
    @patch("agronomist.cli.GitLabClient")
    @patch("agronomist.cli.GitHubClient")
    @patch("agronomist.cli.scan_sources")
    @patch("agronomist.cli.load_config")
    def test_main_bitbucket_token_env_var(
        self,
        mock_load_config,
        mock_scan_sources,
        _mock_gh_cls,
        _mock_gl_cls,
        mock_bb_cls,
        _mock_git_cls,
        monkeypatch,
    ):
        """Test BITBUCKET_TOKEN env var is picked up by BitbucketClient."""
        mock_load_config.return_value = self._config()
        mock_scan_sources.return_value = []
        monkeypatch.setenv("BITBUCKET_TOKEN", "env-bb-token")

        result = main(["report"])

        assert result == 0
        mock_bb_cls.assert_called_once()
        kwargs = mock_bb_cls.call_args.kwargs
        assert kwargs["token"] == "env-bb-token"

    @patch("agronomist.cli.apply_updates")
    @patch("agronomist.cli.GitClient")
    @patch("agronomist.cli.BitbucketClient")
    @patch("agronomist.cli.GitLabClient")
    @patch("agronomist.cli.GitHubClient")
    @patch("agronomist.cli.scan_sources")
    @patch("agronomist.cli.load_config")
    def test_main_resolver_bitbucket(
        self,
        mock_load_config,
        mock_scan_sources,
        _mock_gh_cls,
        _mock_gl_cls,
        mock_bb_cls,
        mock_git_cls,
        _mock_apply,
    ):
        """Test --resolver bitbucket uses BitbucketClient.latest_ref."""
        mock_load_config.return_value = self._config()
        source = _mk_source(
            repo="ws/repo",
            repo_url="https://bitbucket.org/ws/repo.git",
            repo_host="bitbucket.org",
            ref="v1.0.0",
        )
        mock_scan_sources.return_value = [source]

        bb_client = MagicMock()
        bb_client.latest_ref.return_value = "v2.0.0"
        mock_bb_cls.return_value = bb_client
        mock_bb_cls.detect_bitbucket_host.return_value = "https://bitbucket.org"

        git_client = MagicMock()
        mock_git_cls.return_value = git_client

        result = main(["report", "--resolver", "bitbucket"])

        assert result == 0
        bb_client.latest_ref.assert_called_once()

    @patch("agronomist.cli.GitClient")
    @patch("agronomist.cli.BitbucketClient")
    @patch("agronomist.cli.GitLabClient")
    @patch("agronomist.cli.GitHubClient")
    @patch("agronomist.cli.scan_sources")
    @patch("agronomist.cli.load_config")
    def test_main_validate_token_bitbucket_fail(
        self,
        mock_load_config,
        mock_scan_sources,
        mock_gh_cls,
        mock_gl_cls,
        mock_bb_cls,
        _mock_git_cls,
    ):
        """Test --validate-token surfaces Bitbucket auth failures."""
        mock_load_config.return_value = self._config()
        mock_scan_sources.return_value = []

        gh_client = MagicMock()
        gh_client.validate_token.return_value = True
        mock_gh_cls.return_value = gh_client
        gl_client = MagicMock()
        gl_client.validate_token.return_value = True
        mock_gl_cls.return_value = gl_client
        bb_client = MagicMock()
        bb_client.validate_token.side_effect = AuthenticationError(
            "Bitbucket token invalid or expired"
        )
        mock_bb_cls.return_value = bb_client

        result = main(["report", "--validate-token", "--bitbucket-token", "bad"])

        assert result == 1
        bb_client.validate_token.assert_called_once()

    @patch("agronomist.cli.GitClient")
    @patch("agronomist.cli.GitLabClient")
    @patch("agronomist.cli.GitHubClient")
    @patch("agronomist.cli.scan_sources")
    @patch("agronomist.cli.load_config")
    def test_main_validate_token_success_prints(
        self,
        mock_load_config,
        mock_scan_sources,
        mock_gh_cls,
        mock_gl_cls,
        _mock_git_cls,
        capsys,
    ):
        """Test --validate-token prints success when the token is valid."""
        mock_load_config.return_value = self._config()
        mock_scan_sources.return_value = []

        gh_client = MagicMock()
        gh_client.validate_token.return_value = True
        mock_gh_cls.return_value = gh_client
        mock_gl_cls.return_value = MagicMock()

        result = main(["report", "--validate-token", "--github-token", "good"])

        assert result == 0
        gh_client.validate_token.assert_called_once()
        assert "Tokens validated successfully." in capsys.readouterr().out

    @patch("agronomist.cli.GitClient")
    @patch("agronomist.cli.BitbucketClient")
    @patch("agronomist.cli.scan_sources")
    @patch("agronomist.cli.load_config")
    def test_main_bitbucket_resolver_other_host_falls_back_to_git(
        self,
        mock_load_config,
        mock_scan_sources,
        mock_bb_cls,
        mock_git_cls,
    ):
        """Test --resolver bitbucket uses git for non-Bitbucket hosts."""
        mock_load_config.return_value = self._config()
        source = _mk_source(
            repo="org/repo",
            repo_url="https://github.com/org/repo.git",
            repo_host="github.com",
            ref="v1.0.0",
        )
        mock_scan_sources.return_value = [source]
        mock_bb_cls.detect_bitbucket_host.return_value = None

        git_client = MagicMock()
        git_client.latest_ref.return_value = "v2.0.0"
        mock_git_cls.return_value = git_client

        result = main(["report", "--resolver", "bitbucket"])

        assert result == 0
        git_client.latest_ref.assert_called_once()

    @patch("agronomist.cli.GitClient")
    @patch("agronomist.cli.BitbucketClient")
    @patch("agronomist.cli.scan_sources")
    @patch("agronomist.cli.load_config")
    def test_main_auto_resolver_uses_bitbucket(
        self,
        mock_load_config,
        mock_scan_sources,
        mock_bb_cls,
        mock_git_cls,
    ):
        """Test --resolver auto routes Bitbucket hosts to the Bitbucket API."""
        mock_load_config.return_value = self._config()
        source = _mk_source(
            repo="ws/repo",
            repo_url="https://bitbucket.org/ws/repo.git",
            repo_host="bitbucket.org",
            ref="v1.0.0",
        )
        mock_scan_sources.return_value = [source]
        mock_bb_cls.detect_bitbucket_host.return_value = "https://bitbucket.org"

        bb_client = MagicMock()
        bb_client.latest_ref.return_value = "v2.0.0"
        mock_bb_cls.return_value = bb_client
        mock_git_cls.return_value = MagicMock()

        result = main(["report", "--resolver", "auto"])

        assert result == 0
        bb_client.latest_ref.assert_called_once()
