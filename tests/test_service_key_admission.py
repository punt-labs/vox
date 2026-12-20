"""Test punt_vox.setup.service.key_admission: the rules on values keys.env may take."""

from __future__ import annotations

import pytest

from punt_vox.setup.service.key_admission import AwsCredentials, KeyAdmission

_NAMES = frozenset(
    {"OPENAI_API_KEY", "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_PROFILE"}
)
_HEADER = frozenset({"OPENAI_API_KEY", "AWS_ACCESS_KEY_ID"})


@pytest.fixture
def admission() -> KeyAdmission:
    return KeyAdmission(_NAMES, _HEADER)


def test_header_carried_names_must_be_key_names() -> None:
    with pytest.raises(ValueError, match="EXA_API_KEY"):
        KeyAdmission(_NAMES, _HEADER | {"EXA_API_KEY"})


def test_taken_strips_only_the_key_names(admission: KeyAdmission) -> None:
    env = {"OPENAI_API_KEY": " sk-1 ", "HOME": "/home/x", "AWS_PROFILE": "dev"}
    assert admission.taken(env) == {"OPENAI_API_KEY": "sk-1", "AWS_PROFILE": "dev"}


def test_an_empty_value_is_refused(admission: KeyAdmission) -> None:
    assert admission.refusal("AWS_PROFILE", "") == "empty in the environment"


def test_a_header_carried_value_must_be_header_safe(admission: KeyAdmission) -> None:
    assert admission.refusal("OPENAI_API_KEY", "sk ab") is not None
    assert admission.refusal("AWS_PROFILE", "my profile") is None


def test_only_a_differing_writable_credential_replaces(admission: KeyAdmission) -> None:
    stored = {"OPENAI_API_KEY": "sk-old", "AWS_PROFILE": "dev"}
    assert admission.replaces(stored, "OPENAI_API_KEY", "sk-new")
    assert admission.replaces(stored, "AWS_SECRET_ACCESS_KEY", "s") is False
    assert admission.replaces(stored, "AWS_PROFILE", "prod") is False
    assert admission.replaces(stored, "OPENAI_API_KEY", "sk bad") is False


def test_aws_credentials_need_a_whole_writable_pair(admission: KeyAdmission) -> None:
    stored = {"AWS_ACCESS_KEY_ID": "AKIA", "AWS_SECRET_ACCESS_KEY": "s"}
    half = AwsCredentials(admission, stored, {"AWS_ACCESS_KEY_ID": "AKIB"})
    whole = AwsCredentials(
        admission, stored, {"AWS_ACCESS_KEY_ID": "AKIB", "AWS_SECRET_ACCESS_KEY": "t"}
    )
    assert half.unpaired()
    assert not whole.unpaired()
