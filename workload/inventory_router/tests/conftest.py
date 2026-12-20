from types import SimpleNamespace

import pytest


@pytest.fixture
def lambda_context():
    return SimpleNamespace(aws_request_id="req-router-test")
