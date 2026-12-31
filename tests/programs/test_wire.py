"""Tests for the JSON wire-boundary accessor."""

from __future__ import annotations

import pytest

from punt_vox.core.types.programs.wire import JsonObject


class TestParse:
    def test_parses_an_object(self) -> None:
        obj = JsonObject.parse('{"a": 1}', "doc")
        assert obj.require_int("a") == 1

    def test_rejects_a_non_object(self) -> None:
        with pytest.raises(ValueError, match="must be a JSON object"):
            JsonObject.parse("[1, 2]", "doc")

    def test_coerce_rejects_a_scalar(self) -> None:
        with pytest.raises(ValueError, match="must be a JSON object"):
            JsonObject.coerce(7, "doc")


class TestRequire:
    def test_require_str(self) -> None:
        assert JsonObject.parse('{"n": "x"}', "d").require_str("n") == "x"

    def test_require_str_wrong_type(self) -> None:
        with pytest.raises(ValueError, match="must be a string"):
            JsonObject.parse('{"n": 1}', "d").require_str("n")

    def test_require_int(self) -> None:
        assert JsonObject.parse('{"n": 3}', "d").require_int("n") == 3

    def test_require_int_rejects_bool(self) -> None:
        with pytest.raises(ValueError, match="must be an integer"):
            JsonObject.parse('{"n": true}', "d").require_int("n")

    def test_require_int_wrong_type(self) -> None:
        with pytest.raises(ValueError, match="must be an integer"):
            JsonObject.parse('{"n": "x"}', "d").require_int("n")

    def test_require_missing_field(self) -> None:
        with pytest.raises(ValueError, match="missing required field 'n'"):
            JsonObject.parse("{}", "d").require_str("n")

    def test_require_object(self) -> None:
        nested = JsonObject.parse('{"o": {"k": "v"}}', "d").require_object("o")
        assert nested.require_str("k") == "v"

    def test_require_object_wrong_type(self) -> None:
        with pytest.raises(ValueError, match="must be a JSON object"):
            JsonObject.parse('{"o": 1}', "d").require_object("o")

    def test_require_list(self) -> None:
        assert JsonObject.parse('{"xs": [1, 2]}', "d").require_list("xs") == (1, 2)

    def test_require_list_wrong_type(self) -> None:
        with pytest.raises(ValueError, match="must be a list"):
            JsonObject.parse('{"xs": 1}', "d").require_list("xs")


class TestOptional:
    def test_opt_int_present(self) -> None:
        assert JsonObject.parse('{"n": 5}', "d").opt_int("n") == 5

    def test_opt_int_absent(self) -> None:
        assert JsonObject.parse("{}", "d").opt_int("n") is None

    def test_opt_int_present_but_wrong_raises(self) -> None:
        with pytest.raises(ValueError, match="must be an integer"):
            JsonObject.parse('{"n": "x"}', "d").opt_int("n")

    def test_opt_str_present(self) -> None:
        assert JsonObject.parse('{"n": "x"}', "d").opt_str("n") == "x"

    def test_opt_str_absent(self) -> None:
        assert JsonObject.parse("{}", "d").opt_str("n") is None


class TestPretty:
    def test_pretty_round_trips_through_parse(self) -> None:
        text = JsonObject({"name": "Café", "n": 2}, "d").pretty()
        assert JsonObject.parse(text, "d").require_str("name") == "Café"

    def test_pretty_keeps_non_ascii_as_written(self) -> None:
        assert "Café" in JsonObject({"name": "Café"}, "d").pretty()

    def test_pretty_indents_by_two(self) -> None:
        assert JsonObject({"n": 1}, "d").pretty() == '{\n  "n": 1\n}'


class TestCompact:
    def test_compact_is_one_line_even_with_a_newline_in_a_value(self) -> None:
        assert "\n" not in JsonObject({"path": "a\nb"}, "d").compact()

    def test_compact_round_trips_through_parse(self) -> None:
        text = JsonObject({"path": "a\nb", "n": 2}, "d").compact()
        assert JsonObject.parse(text, "d").require_str("path") == "a\nb"


class TestLiteral:
    def test_literal_quotes_and_escapes_a_quote(self) -> None:
        assert JsonObject.literal('say "hi"') == '"say \\"hi\\""'

    def test_literal_escapes_a_newline(self) -> None:
        assert JsonObject.literal("a\nb") == '"a\\nb"'

    def test_literal_renders_any_json_value(self) -> None:
        assert JsonObject.literal([1, "é"]) == '[1, "\\u00e9"]'


class TestCanonical:
    def test_canonical_ignores_key_order(self) -> None:
        first = JsonObject({"b": 1, "a": 2}, "d").canonical()
        assert first == JsonObject({"a": 2, "b": 1}, "d").canonical()

    def test_canonical_is_ascii(self) -> None:
        assert JsonObject({"name": "Café"}, "d").canonical() == '{"name": "Caf\\u00e9"}'


class TestOptBuilt:
    def test_builds_the_nested_object(self) -> None:
        obj = JsonObject.parse('{"a": {"n": 3}}', "d")
        assert obj.opt_built("a", lambda nested: nested.require_int("n")) == 3

    @pytest.mark.parametrize("text", ["{}", '{"a": null}'])
    def test_an_absent_object_is_none(self, text: str) -> None:
        obj = JsonObject.parse(text, "d")
        assert obj.opt_built("a", lambda nested: nested) is None

    def test_a_scalar_is_refused(self) -> None:
        with pytest.raises(ValueError, match="must be a JSON object"):
            JsonObject.parse('{"a": 1}', "d").opt_built("a", lambda nested: nested)


def test_opt_value_returns_a_field_as_parsed() -> None:
    obj = JsonObject.parse('{"a": [1]}', "d")
    assert (obj.opt_value("a"), obj.opt_value("b")) == ([1], None)


class TestNumbers:
    @pytest.mark.parametrize(("text", "number"), [("1.25", 1.25), ("1", 1.0)])
    def test_a_whole_number_is_a_number_too(self, text: str, number: float) -> None:
        value = JsonObject.parse(f'{{"n": {text}}}', "d").require_number("n")

        assert (value, type(value)) == (number, float)

    @pytest.mark.parametrize("text", ["true", '"1.25"', "null"])
    def test_anything_else_is_not(self, text: str) -> None:
        with pytest.raises(ValueError, match="must be a number"):
            JsonObject.parse(f'{{"n": {text}}}', "d").require_number("n")

    def test_an_optional_number_may_be_absent_or_null_and_not_wrong(self) -> None:
        obj = JsonObject.parse('{"none": null, "n": 1.5, "bad": "x"}', "d")

        assert (obj.opt_number("gone"), obj.opt_number("none")) == (None, None)
        assert obj.opt_number("n") == 1.5
        with pytest.raises(ValueError, match="must be a number"):
            obj.opt_number("bad")
