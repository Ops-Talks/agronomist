"""Tests for GitHub client."""

from unittest.mock import MagicMock, patch

import pytest

from agronomist.exceptions import AuthenticationError, NetworkError, ResolverError
from agronomist.github import GitHubClient


class TestGitHubClient:
    """Test GitHubClient class."""

    def test_github_client_initialization_with_token(self):
        """Test initializing GitHubClient with token."""
        client = GitHubClient(base_url="https://api.github.com", token="test-token")
        assert client.token == "test-token"
        assert client.base_url == "https://api.github.com"

    def test_github_client_initialization_without_token(self):
        """Test initializing GitHubClient without token."""
        client = GitHubClient(base_url="https://api.github.com")
        assert client.token is None

    def test_github_client_default_timeout(self):
        """Test GitHubClient has default timeout."""
        client = GitHubClient(base_url="https://api.github.com")
        assert client.timeout == 20

    @patch("requests.Session.get")
    def test_latest_release_tag_success(self, mock_get):
        """Test successfully retrieving latest release."""
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {"tag_name": "v1.2.3"}
        mock_get.return_value = mock_response

        client = GitHubClient(base_url="https://api.github.com")
        result = client.latest_release_tag("example/repo")

        assert result == "v1.2.3"
        mock_get.assert_called_once()

    @patch("requests.Session.get")
    def test_latest_release_tag_not_found(self, mock_get):
        """Test handling 404 response."""
        mock_response = MagicMock()
        mock_response.status_code = 404
        mock_get.return_value = mock_response

        client = GitHubClient(base_url="https://api.github.com")
        result = client.latest_release_tag("nonexistent/repo")

        assert result is None

    @patch("requests.Session.get")
    def test_latest_release_tag_unauthorized(self, mock_get):
        """Test handling 401 unauthorized."""
        mock_response = MagicMock()
        mock_response.status_code = 401
        mock_get.return_value = mock_response

        client = GitHubClient(base_url="https://api.github.com")

        with pytest.raises(AuthenticationError, match="invalid"):
            client.latest_release_tag("example/repo")

    @patch("requests.Session.get")
    def test_latest_release_tag_request_error(self, mock_get):
        """Test request error raises NetworkError."""
        import requests

        mock_get.side_effect = requests.RequestException(
            "Network error",
        )

        client = GitHubClient(
            base_url="https://api.github.com",
        )

        with pytest.raises(NetworkError):
            client.latest_release_tag("example/repo")

    @patch("requests.Session.get")
    def test_validate_token_success(self, mock_get):
        """Test token validation succeeds."""
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_get.return_value = mock_response

        client = GitHubClient(base_url="https://api.github.com", token="valid-token")
        result = client.validate_token()

        assert result is True

    @patch("requests.Session.get")
    def test_validate_token_invalid(self, mock_get):
        """Test invalid token raises AuthenticationError."""
        mock_response = MagicMock()
        mock_response.status_code = 401
        mock_get.return_value = mock_response

        client = GitHubClient(
            base_url="https://api.github.com",
            token="invalid-token",
        )

        with pytest.raises(
            AuthenticationError,
            match="invalid",
        ):
            client.validate_token()

    @patch("requests.Session.get")
    def test_validate_token_without_token(self, mock_get):
        """Test token validation returns true when no token."""
        client = GitHubClient(base_url="https://api.github.com")
        result = client.validate_token()

        # Should return true if no token
        assert result is True
        # Should not make any requests
        mock_get.assert_not_called()

    @patch("requests.Session.get")
    def test_headers_with_token(self, mock_get):
        """Test that token is included in headers."""
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {"tag_name": "v1.0.0"}
        mock_get.return_value = mock_response

        client = GitHubClient(base_url="https://api.github.com", token="my-token")
        client.latest_release_tag("example/repo")

        # Check that headers were passed
        call_kwargs = mock_get.call_args[1]
        assert "headers" in call_kwargs
        assert "Authorization" in call_kwargs["headers"]

    @patch("requests.Session.get")
    def test_latest_tag_success(self, mock_get):
        """Test successfully retrieving latest tag."""
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = [{"name": "v9.9.9"}]
        mock_get.return_value = mock_response

        client = GitHubClient(base_url="https://api.github.com")
        result = client.latest_tag("example/repo")

        assert result == "v9.9.9"

    @patch("requests.Session.get")
    def test_latest_tag_empty_list(self, mock_get):
        """Test latest_tag returns None when tag list is empty."""
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = []
        mock_get.return_value = mock_response

        client = GitHubClient(base_url="https://api.github.com")
        result = client.latest_tag("example/repo")

        assert result is None

    @patch("requests.Session.get")
    def test_latest_tag_forbidden(self, mock_get):
        """Test latest_tag handles 403 response."""
        mock_response = MagicMock()
        mock_response.status_code = 403
        mock_get.return_value = mock_response

        client = GitHubClient(base_url="https://api.github.com")

        with pytest.raises(AuthenticationError, match="permissions"):
            client.latest_tag("example/repo")

    @patch("requests.Session.get")
    def test_latest_tag_request_error(self, mock_get):
        """Test request error raises NetworkError."""
        import requests

        mock_get.side_effect = requests.RequestException(
            "Network error",
        )

        client = GitHubClient(
            base_url="https://api.github.com",
        )

        with pytest.raises(NetworkError):
            client.latest_tag("example/repo")

    @patch.object(GitHubClient, "latest_tag")
    @patch.object(GitHubClient, "latest_release_tag")
    def test_latest_ref_prefers_release_tag(self, mock_release, mock_tag):
        """Test latest_ref returns release tag when available."""
        mock_release.return_value = "v2.0.0"

        client = GitHubClient(base_url="https://api.github.com")
        result = client.latest_ref("example/repo")

        assert result == "v2.0.0"
        mock_tag.assert_not_called()

    @patch.object(GitHubClient, "latest_tag")
    @patch.object(GitHubClient, "latest_release_tag")
    def test_latest_ref_falls_back_to_latest_tag(self, mock_release, mock_tag):
        """Test latest_ref falls back to latest_tag when no release tag exists."""
        mock_release.return_value = None
        mock_tag.return_value = "v1.8.0"

        client = GitHubClient(base_url="https://api.github.com")
        result = client.latest_ref("example/repo")

        assert result == "v1.8.0"
        mock_tag.assert_called_once_with("example/repo")

    @patch("requests.Session.get")
    def test_validate_token_forbidden(self, mock_get):
        """Test forbidden token raises AuthenticationError."""
        mock_response = MagicMock()
        mock_response.status_code = 403
        mock_get.return_value = mock_response

        client = GitHubClient(
            base_url="https://api.github.com",
            token="bad-token",
        )

        with pytest.raises(
            AuthenticationError,
            match="permissions",
        ):
            client.validate_token()

    @patch("requests.Session.get")
    def test_validate_token_request_exception(self, mock_get):
        """Test request exception raises AuthenticationError."""
        import requests

        mock_get.side_effect = requests.RequestException(
            "Connection refused",
        )

        client = GitHubClient(
            base_url="https://api.github.com",
            token="some-token",
        )

        with pytest.raises(AuthenticationError):
            client.validate_token()

    def test_headers_without_token(self):
        """Test _headers returns Accept header only without token."""
        client = GitHubClient(base_url="https://api.github.com")
        headers = client._headers()

        assert "Accept" in headers
        assert "Authorization" not in headers

    @patch("requests.Session.get")
    def test_latest_release_tag_forbidden(self, mock_get):
        """Test handling 403 forbidden for release tag."""
        mock_response = MagicMock()
        mock_response.status_code = 403
        mock_get.return_value = mock_response

        client = GitHubClient(base_url="https://api.github.com")

        with pytest.raises(AuthenticationError, match="permissions"):
            client.latest_release_tag("example/repo")

    @patch("requests.Session.get")
    def test_latest_tag_not_found_raises_resolver_error(self, mock_get):
        mock_response = MagicMock()
        mock_response.status_code = 404
        mock_get.return_value = mock_response

        client = GitHubClient(base_url="https://api.github.com")

        with pytest.raises(ResolverError, match="not found"):
            client.latest_tag("missing/repo")

    @patch.object(GitHubClient, "latest_tag")
    @patch.object(GitHubClient, "latest_release_tag")
    def test_latest_ref_propagates_tag_network_error(self, mock_release, mock_tag):
        mock_release.return_value = None
        mock_tag.side_effect = NetworkError("API timeout")

        client = GitHubClient(base_url="https://api.github.com")

        with pytest.raises(NetworkError, match="API timeout"):
            client.latest_ref("example/repo")

    @patch("requests.Session.get")
    def test_latest_tag_unauthorized(self, mock_get):
        """Test latest_tag raises AuthenticationError on 401."""
        mock_response = MagicMock()
        mock_response.status_code = 401
        mock_get.return_value = mock_response

        client = GitHubClient(base_url="https://api.github.com")

        with pytest.raises(AuthenticationError, match="invalid"):
            client.latest_tag("example/repo")
