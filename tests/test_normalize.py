"""Tests for punt_vox.daemon.speech.normalize — programmer string normalization."""

from __future__ import annotations

import pytest

from punt_vox.daemon.speech.normalize import (
    SpeechText,
    normalize_for_speech,
    strip_vibe_tags,
)

# ---------------------------------------------------------------------------
# snake_case splitting
# ---------------------------------------------------------------------------


class TestSnakeCase:
    def test_simple_snake_case(self) -> None:
        assert normalize_for_speech("hello_world") == "hello world"

    def test_eof_received(self) -> None:
        assert normalize_for_speech("eof_received") == "E O F received"

    def test_multiple_underscores(self) -> None:
        assert normalize_for_speech("on_data_received") == "on data received"

    def test_leading_underscore(self) -> None:
        # Leading underscore → empty first part, skipped
        assert normalize_for_speech("_private") == "private"

    def test_trailing_underscore(self) -> None:
        assert normalize_for_speech("value_") == "value"

    def test_all_caps_snake(self) -> None:
        assert normalize_for_speech("MAX_RETRY_COUNT") == "MAX RETRY COUNT"

    def test_mixed_snake_camel(self) -> None:
        assert normalize_for_speech("get_fileName") == "get file name"

    def test_mixed_snake_camel_with_abbreviation(self) -> None:
        assert normalize_for_speech("read_stdin") == "read standard input"

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("read_stdIn", "read standard input"),
            ("write_stdOut", "write standard output"),
            ("read_stdErr", "read standard error"),
            ("eOf_received", "E O F received"),
            ("stdIn", "std in"),
        ],
    )
    def test_snake_case_expands_whole_mixed_case_parts(
        self, text: str, expected: str
    ) -> None:
        assert normalize_for_speech(text) == expected


# ---------------------------------------------------------------------------
# camelCase / PascalCase splitting
# ---------------------------------------------------------------------------


class TestCamelCase:
    def test_simple_camel(self) -> None:
        assert normalize_for_speech("fileName") == "file name"

    def test_pascal_case(self) -> None:
        assert normalize_for_speech("FileName") == "file name"

    def test_multiple_humps(self) -> None:
        assert normalize_for_speech("onDataReceived") == "on data received"

    def test_acronym_prefix(self) -> None:
        # HTMLParser → HTML Parser → H T M L parser
        assert normalize_for_speech("HTMLParser") == "H T M L parser"

    def test_acronym_suffix(self) -> None:
        assert normalize_for_speech("parseHTML") == "parse H T M L"


# ---------------------------------------------------------------------------
# Abbreviation expansion
# ---------------------------------------------------------------------------


class TestAbbreviations:
    def test_stderr(self) -> None:
        assert normalize_for_speech("stderr") == "standard error"

    def test_stdout(self) -> None:
        assert normalize_for_speech("stdout") == "standard output"

    def test_stdin(self) -> None:
        assert normalize_for_speech("stdin") == "standard input"

    def test_eof_standalone(self) -> None:
        assert normalize_for_speech("eof") == "E O F"

    def test_case_insensitive(self) -> None:
        assert normalize_for_speech("STDERR") == "standard error"

    def test_abbreviation_in_sentence(self) -> None:
        assert (
            normalize_for_speech("Check stderr for errors")
            == "Check standard error for errors"
        )

    def test_abbreviation_with_punctuation(self) -> None:
        assert normalize_for_speech("(stderr)") == "standard error"

    def test_repo(self) -> None:
        assert normalize_for_speech("repo") == "repository"

    def test_config(self) -> None:
        assert normalize_for_speech("config") == "configuration"

    def test_lol(self) -> None:
        assert normalize_for_speech("lol") == "laughing out loud"

    def test_rofl(self) -> None:
        assert normalize_for_speech("ROFL") == "rolling on the floor laughing"

    def test_lmao(self) -> None:
        assert normalize_for_speech("lmao") == "laughing my ass off"

    def test_lmfao(self) -> None:
        assert normalize_for_speech("lmfao") == "laughing my head off"

    def test_smh(self) -> None:
        assert normalize_for_speech("smh") == "shaking my head"

    def test_omg(self) -> None:
        assert normalize_for_speech("OMG") == "oh my god"

    def test_wtf(self) -> None:
        assert normalize_for_speech("WTF") == "what the heck"


# ---------------------------------------------------------------------------
# File paths — should be left alone
# ---------------------------------------------------------------------------


class TestFilePaths:
    def test_absolute_path(self) -> None:
        assert normalize_for_speech("/usr/local/bin") == "/usr/local/bin"

    def test_home_path(self) -> None:
        assert normalize_for_speech("~/Documents") == "~/Documents"

    def test_relative_path(self) -> None:
        assert normalize_for_speech("./src/main.py") == "./src/main.py"

    def test_path_in_sentence(self) -> None:
        result = normalize_for_speech("Check /usr/local/bin for binaries")
        assert "/usr/local/bin" in result


# ---------------------------------------------------------------------------
# Mixed text
# ---------------------------------------------------------------------------


class TestMixedText:
    def test_natural_english_unchanged(self) -> None:
        text = "This is a normal sentence."
        assert normalize_for_speech(text) == text

    def test_mixed_programmer_and_english(self) -> None:
        result = normalize_for_speech("The eof_received handler uses stderr")
        assert result == "The E O F received handler uses standard error"

    def test_empty_string(self) -> None:
        assert normalize_for_speech("") == ""

    def test_whitespace_only(self) -> None:
        assert normalize_for_speech("   ") == ""

    def test_single_word(self) -> None:
        assert normalize_for_speech("hello") == "hello"

    def test_preserves_numbers(self) -> None:
        assert normalize_for_speech("port 8080") == "port 8080"


# ---------------------------------------------------------------------------
# Idempotency
# ---------------------------------------------------------------------------


class TestIdempotency:
    @pytest.mark.parametrize(
        "text",
        [
            "eof_received",
            "fileName",
            "stderr",
            "The eof_received handler uses stderr",
            "normal sentence",
            "/usr/local/bin",
            "`prefix[draft](/help)suffix`",
        ],
    )
    def test_idempotent(self, text: str) -> None:
        once = normalize_for_speech(text)
        twice = normalize_for_speech(once)
        assert once == twice


# ---------------------------------------------------------------------------
# Edge cases
# ---------------------------------------------------------------------------


class TestEdgeCases:
    def test_single_char(self) -> None:
        assert normalize_for_speech("x") == "x"

    def test_all_caps_short(self) -> None:
        # Two-letter ALL_CAPS: spaced unless in pronounceable allowlist
        assert normalize_for_speech("IO") == "I O"

    def test_number_in_identifier(self) -> None:
        assert normalize_for_speech("value2key") == "value 2 key"

    def test_snake_with_abbreviation_parts(self) -> None:
        assert normalize_for_speech("stdin_reader") == "standard input reader"

    def test_punctuation_preserved(self) -> None:
        # Non-speech symbols (parens) stripped; prosody punctuation (comma) kept
        assert normalize_for_speech("(fileName),") == "file name,"

    def test_expression_tags_stripped(self) -> None:
        # Brackets are non-speech symbols — normalize drops them,
        # keeping the inner word.
        result = normalize_for_speech("[warm] Hello world")
        assert result == "warm Hello world"


# ---------------------------------------------------------------------------
# Acronym spacing
# ---------------------------------------------------------------------------


class TestAcronymSpacing:
    def test_decomposed_acronym_keeps_marks_with_their_letters(self) -> None:
        assert normalize_for_speech("CAFE\u0301") == "C A F E\u0301"

    def test_pronounceable_acronym_keeps_combining_marks_without_spacing(self) -> None:
        assert normalize_for_speech("OK\u0301") == "OK\u0301"

    def test_ocr_spaced(self) -> None:
        assert normalize_for_speech("OCR") == "O C R"

    def test_mcp_spaced(self) -> None:
        assert normalize_for_speech("MCP") == "M C P"

    def test_tts_spaced(self) -> None:
        assert normalize_for_speech("TTS") == "T T S"

    def test_cli_spaced(self) -> None:
        assert normalize_for_speech("CLI") == "C L I"

    def test_html_spaced(self) -> None:
        assert normalize_for_speech("HTML") == "H T M L"

    def test_api_spaced(self) -> None:
        assert normalize_for_speech("API") == "A P I"

    def test_json_pronounceable(self) -> None:
        assert normalize_for_speech("JSON") == "JSON"

    def test_nats_pronounceable(self) -> None:
        assert normalize_for_speech("NATS") == "NATS"

    def test_sql_pronounceable(self) -> None:
        assert normalize_for_speech("SQL") == "SQL"

    def test_aws_pronounceable(self) -> None:
        assert normalize_for_speech("AWS") == "AWS"

    def test_io_spaced(self) -> None:
        assert normalize_for_speech("IO") == "I O"

    def test_ok_pronounceable(self) -> None:
        assert normalize_for_speech("OK") == "OK"

    def test_long_caps_unchanged(self) -> None:
        assert normalize_for_speech("SIGNAL") == "SIGNAL"

    def test_mp3_spaced(self) -> None:
        # camelCase split "MP" + "3", then MP gets spaced → "M P 3"
        assert normalize_for_speech("MP3") == "M P 3"

    def test_acronym_in_camel(self) -> None:
        assert normalize_for_speech("HTMLParser") == "H T M L parser"

    def test_known_abbreviation_in_camel(self) -> None:
        assert normalize_for_speech("parseSTDERR") == "parse standard error"

    def test_acronym_with_punctuation(self) -> None:
        assert normalize_for_speech("(CLI)") == "C L I"

    def test_max_pronounceable(self) -> None:
        assert normalize_for_speech("MAX") == "MAX"

    def test_idempotent_spaced(self) -> None:
        once = normalize_for_speech("OCR")
        twice = normalize_for_speech(once)
        assert once == twice == "O C R"

    def test_idempotent_eof(self) -> None:
        once = normalize_for_speech("eof")
        twice = normalize_for_speech(once)
        assert once == twice == "E O F"

    def test_vibe_tag_with_acronym(self) -> None:
        result = normalize_for_speech("[warm] The OCR failed")
        assert "warm" in result
        assert "O C R" in result


# ---------------------------------------------------------------------------
# Non-speech symbol stripping
# ---------------------------------------------------------------------------


class TestSymbolStripping:
    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("-$5 off", "minus 5 dollars off"),
            ("-€20", "minus 20 euros"),
            ("€-20", "minus 20 euros"),
            ("€\u221220", "minus 20 euros"),
            ("$-5", "minus 5 dollars"),
            ("-$5.50", "minus 5 dollars and 50 cents"),
            ("$5", "5 dollars"),
            ("-$5._", "minus 5 dollars."),
            ("_-$5._", "minus 5 dollars."),
            ("_Pay -$5._", "pay minus 5 dollars."),
        ],
    )
    def test_currency_amounts_survive(self, text: str, expected: str) -> None:
        normalized = normalize_for_speech(text)
        assert normalized == expected
        assert normalize_for_speech(normalized) == normalized

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("I paid 5€.", "I paid 5 euros."),
            ("It cost 12.50$!", "It cost 12 dollars and 50 cents!"),
            ("It cost (1£), not 1,000£.", "It cost 1 pound, not 1,000 pounds."),
            ("It cost -5.50€.", "It cost minus 5 euros and 50 cents."),
            ("I paid €5.", "I paid 5 euros."),
            (
                "I paid €1,50, not 1,50€.",
                "I paid 1 euro and 50 cents, not 1 euro and 50 cents.",
            ),
            (
                "Use `prices 5€ or $5` then pay 5€.",
                "Use prices 5 or dollar sign 5 then pay 5 euros.",
            ),
            ("Use `prices 5€ or $5`.", "Use prices 5 or dollar sign 5."),
            ("See /tmp/5€.", "See /tmp/5."),
        ],
    )
    def test_suffix_currency_is_prose_money(self, text: str, expected: str) -> None:
        normalized = normalize_for_speech(text)
        assert normalized == expected
        assert normalize_for_speech(normalized) == normalized

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("$5off", "5 dollars off"),
            ("-$5off", "minus 5 dollars off"),
            ("$5/repo", "5 dollars per repository"),
            ("$5/month", "5 dollars per month"),
            ("$5/user/month", "5 dollars per user per month"),
            ("-₹5/घंटा", "minus 5 rupees per घंटा"),
            ("€5/cafe\u0301", "5 euros per cafe\u0301"),
            ("$10k", "10 thousand dollars"),
            ("$1thousand", "1 thousand dollars"),
            ("$1million", "1 million dollars"),
            ("$1billion", "1 billion dollars"),
            ("$1trillion", "1 trillion dollars"),
            ("We saved $1 million", "We saved 1 million dollars"),
            ("$1 million\u2019s worth", "1 million dollars worth"),
            (
                "We saved $1 million—enough to retire",
                "We saved 1 million dollars—enough to retire",
            ),
            ("$2.5 billion,", "2.5 billion dollars,"),
            ("$10 thousand", "10 thousand dollars"),
            ("$1 trillion", "1 trillion dollars"),
            ("(-€1,50 MILLION)", "minus 1.50 million euros"),
            ("£2\N{NO-BREAK SPACE}million/month", "2 million pounds per month"),
            ("$1 millionth", "1 dollar millionth"),
            ("$1 million-dollar plan", "1 dollar million-dollar plan"),
            ("$1\nmillion", "1 dollar million"),
            ("$5 m", "5 dollars m"),
            ("$5-$10", "5 dollars to 10 dollars"),
            ("$5\u201310", "5 to 10 dollars"),
            ("$5k\u201310", "5 thousand to 10 thousand dollars"),
            ("$5\u201310K", "5 to 10 thousand dollars"),
            ("$500,000\u20131M", "500,000 to 1 million dollars"),
            ("$5k\u201310million/month", "5 thousand to 10 million dollars per month"),
            ("£.50\u20131.25/day", "0.50 to 1.25 pounds per day"),
            ("$10k/month", "10 thousand dollars per month"),
            ("$5-$10/month", "5 dollars to 10 dollars per month"),
            ("$5k-$10k", "5 thousand dollars to 10 thousand dollars"),
            ("$1 million-$2 million", "1 million dollars to 2 million dollars"),
            ("$5\u201310 million", "5 to 10 million dollars"),
            ("(+€1/day),", "plus 1 euro per day,"),
            ("\u2212£1.5K", "minus 1.5 thousand pounds"),
            ("-$10\u2013-$5", "minus 10 dollars to minus 5 dollars"),
            (
                "Use `$5off` then pay $5off.",
                "Use dollar sign 5 off then pay 5 dollars off.",
            ),
            ("Use /tmp/$5off", "Use /tmp/$5off"),
        ],
    )
    def test_attached_and_compound_currency(self, text: str, expected: str) -> None:
        assert normalize_for_speech(text) == expected
        assert normalize_for_speech(expected) == expected

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("Use `$1` then pay $5", "Use dollar sign 1 then pay 5 dollars"),
            (
                "Use `$1 million` then pay $1 million",
                "Use dollar sign 1 million then pay 1 million dollars",
            ),
            (
                "Use `$1suffix prefix$2` then pay $5",
                "Use dollar sign 1 suffix prefix dollar sign 2 then pay 5 dollars",
            ),
            (
                "Use ``printf ` $1 $2`` then pay -$5",
                "Use printf dollar sign 1 dollar sign 2 then pay minus 5 dollars",
            ),
            ("Use (`$1`), not $1", "Use dollar sign 1, not 1 dollar"),
            ("Use `_-$5._`, not -$5", "Use minus dollar sign 5., not minus 5 dollars"),
            ("Use `arg\n$1` then pay $5", "Use arg dollar sign 1 then pay 5 dollars"),
            (r"Use \ `$1\` then pay -$5", "Use dollar sign 1 then pay minus 5 dollars"),
            (r"Use \`$1\` then pay -$5", "Use 1 dollar then pay minus 5 dollars"),
            ("Use ``$1` then pay -$5", "Use 1 dollar then pay minus 5 dollars"),
            ("Use ` here\n\nPay -$5 there `", "Use here Pay minus 5 dollars there"),
            (
                "Use ` here\n# Heading\nPay -$5 there `",
                "Use here Heading Pay minus 5 dollars there",
            ),
            (
                "```sh\necho\n\n```\nPay -$5 here\n```sh\necho\n\n```",
                "sh echo Pay minus 5 dollars here sh echo",
            ),
            (
                "- Use ` here\n- Pay -$5 there `",
                "Use here Pay minus 5 dollars there",
            ),
            (
                "> Use ` here\n>\n> Pay -$5 there `",
                "Use here Pay minus 5 dollars there",
            ),
            ("Use `$1\n> pay $5`", "Use 1 dollar pay 5 dollars"),
            (
                "- Use ` here\n    - Pay $1 there `",
                "Use here Pay 1 dollar there",
            ),
            (
                "Use ` here\n***\nPay -$5 there `",
                "Use here Pay minus 5 dollars there",
            ),
            ("Use `/tmp/$1`", "Use /tmp/$1"),
            ("Use /tmp/`$1`", "Use /tmp/`$1"),
            ("Use /tmp/`$1 $2`", "Use /tmp/`$1 dollar sign 2"),
            ("Use /tmp/ `$1`", "Use /tmp dollar sign 1"),
            ("Use `../prices/$5`", "Use ../prices/$5"),
            ("Use `./price reports/$5`", "Use ./price reports/$5"),
            ("Use `./price $5`", "Use ./price dollar sign 5"),
            ("Use `“/tmp/$5”` then pay $5", "Use /tmp/$5 then pay 5 dollars"),
            (
                "Use `$HOME/prices/$5` then pay $5",
                "Use HOME/prices/$5 then pay 5 dollars",
            ),
            (r"Use `\/tmp/$5` then pay $5", "Use /tmp/$5 then pay 5 dollars"),
            (r"Use `prices\/$5` then pay $5", r"Use prices\/$5 then pay 5 dollars"),
            (
                "Use `echo $((total/$2))` then pay $5",
                "Use echo total/dollar sign 2 then pay 5 dollars",
            ),
            (
                "Use ` here\nTitle\n=====\nPay -$5 there `",
                "Use here Title Pay minus 5 dollars there",
            ),
            ("```\nx\n```\t\nUse `$5` now", "x Use dollar sign 5 now"),
        ],
    )
    def test_currency_bypassed_only_inside_code_spans(
        self, text: str, expected: str
    ) -> None:
        assert normalize_for_speech(text) == expected
        assert normalize_for_speech(expected) == expected

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("-5", "-5"),
            ("temperature (-2.5 C)", "temperature -2.5 C"),
            ("delta [\u22123.5],", "delta \u22123.5,"),
            ("-.5", "-.5"),
            ("-5ms", "-5 ms"),
            ("--5", "5"),
            ("- --help well-known 1-5", "help well-known 1-5"),
        ],
    )
    def test_only_numeric_minus_signs_survive(self, text: str, expected: str) -> None:
        assert normalize_for_speech(text) == expected
        assert normalize_for_speech(expected) == expected

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("cafe\u0301", "cafe\u0301"),
            ("हिन्दी", "हिन्दी"),
            ("(a\u0323\u0301),", "a\u0323\u0301,"),
            ("hello\u2764\ufe0f!", "hello!"),
            ("\u0301 hello", "hello"),
            ("1\ufe0f\u20e3", "1"),
            ("press 1\ufe0f\u20e3!", "press 1!"),
            ("1\ufe0f!", "1!"),
            ("字\U000e0100", "字"),
        ],
    )
    def test_combining_marks_on_letters_survive(self, text: str, expected: str) -> None:
        assert normalize_for_speech(text) == expected

    def test_parentheses_stripped(self) -> None:
        assert normalize_for_speech("only (10m TTL)") == "only 10 m T T L"

    def test_brackets_stripped(self) -> None:
        assert normalize_for_speech("[calm] hello") == "calm hello"

    def test_curly_braces_stripped(self) -> None:
        assert normalize_for_speech("{key: value}") == "key: value"

    def test_prosody_comma_kept(self) -> None:
        assert normalize_for_speech("hello, world") == "hello, world"

    def test_prosody_question_mark_kept(self) -> None:
        assert normalize_for_speech("really?") == "really?"

    def test_prosody_exclamation_kept(self) -> None:
        assert normalize_for_speech("done!") == "done!"

    def test_prosody_colon_kept(self) -> None:
        assert normalize_for_speech("value:") == "value:"

    def test_prosody_period_kept(self) -> None:
        assert normalize_for_speech("end.") == "end."

    def test_mixed_symbols_and_prosody(self) -> None:
        # Parens stripped, comma kept
        assert normalize_for_speech("(fileName),") == "file name,"

    def test_slash_command_preserved(self) -> None:
        # Leading / is a file path prefix — token skipped entirely
        assert normalize_for_speech("/wall") == "/wall"

    def test_wrapped_file_path(self) -> None:
        # Parens stripped, file path core preserved
        assert normalize_for_speech("(/usr/local/bin)") == "/usr/local/bin"

    def test_wrapped_file_path_with_prosody(self) -> None:
        assert normalize_for_speech("(/usr/local/bin),") == "/usr/local/bin,"

    def test_punctuation_only_token_dropped(self) -> None:
        assert normalize_for_speech("hello () world") == "hello world"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("if x < 3 then x > 1", "if x less than 3 then x greater than 1"),
        ("x != y; x == y", "x not equal to y; x equal to y"),
        ("x > 1!", "x greater than 1!"),
        (
            "x <= -3 and x >= 1",
            "x less than or equal to -3 and x greater than or equal to 1",
        ),
        ("`(x) < 3`", "x less than 3"),
        ("**x** > 3", "x greater than 3"),
        ("_x_ < 3", "x less than 3"),
        ("\u201cx < 3\u201d", "x less than 3"),
        ("[x < 3](/limits)", "x less than 3"),
        ("[1. > 0](/limits)", "1. greater than 0"),
        ("[![x < 3](limits.png)](/limits)", "x less than 3"),
        ("3 > 2 >[Chapter](/guide)", "3 greater than 2 Chapter"),
        ("[Chapter](/guide)> 3 > 2", "Chapter 3 greater than 2"),
        ("50% < x", "50 percent less than x"),
        ("-3 < x < 3", "-3 less than x less than 3"),
        ("0 <= x < y", "0 less than or equal to x less than y"),
        ("x > y >= 1", "x greater than y greater than or equal to 1"),
        ("x < y == 3", "x less than y equal to 3"),
        ("x != y > 3", "x not equal to y greater than 3"),
        ("total <= limit", "total less than or equal to limit"),
        ("0 <= idx < n", "0 less than or equal to idx n"),
        ("3 > 2 > 1", "3 greater than 2 greater than 1"),
        ("x < 1.5 and 3 > y", "x less than 1.5 and 3 greater than y"),
        ("$5 < 10", "5 dollars less than 10"),
        ("5€ < 10", "5 euros less than 10"),
        ("$1 million < x", "1 million dollars less than x"),
        (
            "x < $1 million/year < y",
            "x less than 1 million dollars per year less than y",
        ),
        ("a == $1 million", "a equal to 1 million dollars"),
        ("0x10 < 0x20", "0 x 10 less than 0 x 20"),
    ],
)
def test_standalone_comparisons_are_spoken(text: str, expected: str) -> None:
    assert normalize_for_speech(text) == expected
    assert SpeechText.for_synthesis(text, expressive=False) == expected
    assert SpeechText.for_synthesis(f"[warm] {text}", expressive=True) == (
        f"[warm] {expected}"
    )


def test_comparisons_survive_inline_expressive_tags() -> None:
    text = "if x [warm] < [serious] 3"
    assert SpeechText.for_synthesis(text, expressive=True) == (
        "if x [warm] less than [serious] 3"
    )
    assert SpeechText.for_synthesis(text, expressive=False) == "if x less than 3"


def test_comparison_before_an_attached_expressive_tag() -> None:
    assert SpeechText.for_synthesis("x < 3[sighs]", expressive=True) == (
        "x less than 3 [sighs]"
    )
    assert SpeechText.for_synthesis("x < 3[sighs]", expressive=False) == "x less than 3"


def test_link_label_brackets_are_not_expressive_tags() -> None:
    text = "[x == [expected]](/tests)"
    assert SpeechText.for_synthesis(text, expressive=True) == "x equal to expected"


def test_nested_link_spans_keep_existing_markdown_speech() -> None:
    text = "[![read [policy](/policy)](/badge)](/guide)"
    assert SpeechText.for_synthesis(text, expressive=True) == "read policy"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("See Settings > Voice > Provider", "See Settings Voice Provider"),
        ("Chapter 2 > Section 3", "Chapter 2 Section 3"),
        ("Menu > A > B and Home > 2 > 3", "Menu A B and Home 2 3"),
        ("[A](/guide) > [B](/settings)", "A B"),
        ("[Chapter](/guide) > 2 > 3", "Chapter 2 3"),
        ("3 > 2 > [Chapter](/guide)", "3 2 Chapter"),
        ("[label](<foo 3 > 'a')", "label"),
        ("echo 3 > out", "echo 3 out"),
        ("cat a > b", "cat a b"),
        ("echo 3 > out.txt", "echo 3 out.txt"),
        ("x <- 3 or x <=3 or x <> 3", "x 3 or x 3 or x 3"),
        ("x === y and x >> 3", "x y and x 3"),
        ("x <\n3", "x 3"),
        ("1. > 0", "1. 0"),
        ("x <\u20283", "x 3"),
        ("x\n> 3\r1) > > 2\n- > 4", "x 3 1 2 4"),
        ("x<3 with <https://example.org>", "x<3 with https://example.org"),
    ],
)
def test_ambiguous_angle_tokens_are_not_spoken(text: str, expected: str) -> None:
    assert normalize_for_speech(text) == expected


# ---------------------------------------------------------------------------
# strip_vibe_tags
# ---------------------------------------------------------------------------


class TestStripVibeTags:
    """Tests for strip_vibe_tags — removal of ElevenLabs expressive tags."""

    def test_single_word_tag(self) -> None:
        assert strip_vibe_tags("[serious] Hello world") == "Hello world"

    def test_two_word_tag_preserved(self) -> None:
        """Two-word bracketed tokens are NOT stripped."""
        text = "[slow breath] Hello world"
        assert strip_vibe_tags(text) == text

    def test_tag_at_end(self) -> None:
        assert strip_vibe_tags("Hello world [warm]") == "Hello world"

    def test_tag_in_middle(self) -> None:
        assert strip_vibe_tags("Hello [excited] world") == "Hello world"

    def test_multiple_tags(self) -> None:
        assert strip_vibe_tags("[serious] [warm] Hello world") == "Hello world"

    def test_no_tags_passthrough(self) -> None:
        assert strip_vibe_tags("Hello world") == "Hello world"

    def test_empty_string(self) -> None:
        assert strip_vibe_tags("") == ""

    def test_all_tags_returns_original(self) -> None:
        """When stripping removes all content, return the original text."""
        assert strip_vibe_tags("[serious] [warm]") == "[serious] [warm]"

    def test_single_tag_only_returns_original(self) -> None:
        assert strip_vibe_tags("[calm]") == "[calm]"

    def test_preserves_uppercase_brackets(self) -> None:
        assert strip_vibe_tags("[IMPORTANT] Hello") == "[IMPORTANT] Hello"

    def test_preserves_numbered_brackets(self) -> None:
        assert strip_vibe_tags("[1] Hello") == "[1] Hello"

    def test_preserves_figure_reference(self) -> None:
        assert strip_vibe_tags("[Figure 1] Hello") == "[Figure 1] Hello"

    def test_preserves_mixed_case_brackets(self) -> None:
        assert strip_vibe_tags("[Figure A] Hello") == "[Figure A] Hello"

    def test_preserves_three_word_brackets(self) -> None:
        text = "[citation needed here] Hello"
        assert strip_vibe_tags(text) == text

    def test_tag_with_digits_not_stripped(self) -> None:
        assert strip_vibe_tags("[excited2] Hello") == "[excited2] Hello"

    def test_sighs_tag(self) -> None:
        assert strip_vibe_tags("[sighs] Hello world") == "Hello world"

    def test_multiple_positions(self) -> None:
        result = strip_vibe_tags("[warm] Start [excited] middle [calm] end")
        assert result == "Start middle end"

    def test_whitespace_collapsed(self) -> None:
        result = strip_vibe_tags("[warm]  Hello  [calm]  world")
        assert result == "Hello world"

    @pytest.mark.parametrize(
        ("input_text", "expected"),
        [
            ("[serious] Hello", "Hello"),
            ("Hello [warm]", "Hello"),
            ("[slow breath] text", "[slow breath] text"),
            ("[sighs] sigh", "sigh"),
            ("no tags here", "no tags here"),
            ("[Figure 1] caption", "[Figure 1] caption"),
            ("[1] item", "[1] item"),
            ("[LOUD] text", "[LOUD] text"),
        ],
    )
    def test_parametrized(self, input_text: str, expected: str) -> None:
        assert strip_vibe_tags(input_text) == expected


class TestLanguageNames:
    def test_cpp_and_csharp_are_spoken_distinctly(self) -> None:
        assert normalize_for_speech("I write C++ and C#.") == (
            "I write C plus plus and C sharp."
        )

    def test_underscore_emphasis_keeps_language_names(self) -> None:
        assert normalize_for_speech("I like _C#_ and __C++__.") == (
            "I like C sharp and C plus plus."
        )

    def test_language_names_are_idempotent(self) -> None:
        once = normalize_for_speech("Port the C# tool to C++.")
        assert normalize_for_speech(once) == once


class TestPercentages:
    def test_percentage_keeps_its_unit(self) -> None:
        assert normalize_for_speech("Error rate is 5%.") == "Error rate is 5 percent."

    def test_percentage_differs_from_bare_count(self) -> None:
        assert normalize_for_speech("Error rate is 5%.") != normalize_for_speech(
            "Error rate is 5."
        )

    def test_code_modulo_is_unchanged(self) -> None:
        assert normalize_for_speech("x %= 2 and a%b") == "x 2 and a%b"

    def test_percentage_range_says_to(self) -> None:
        assert (
            normalize_for_speech("Coverage held at 85%\u201390% this week.")
            == "Coverage held at 85 percent to 90 percent this week."
        )

    def test_percentages_are_idempotent(self) -> None:
        once = normalize_for_speech("Coverage rose from 85% to 92.5%.")
        assert normalize_for_speech(once) == once
