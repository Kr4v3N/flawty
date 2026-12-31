from valkeep.template import fill, fill_path, references


def test_whole_reference_keeps_the_type() -> None:
    assert fill({"a": "${amount}", "b": ["${amount}"]}, {"amount": 5}) == {"a": 5, "b": [5]}


def test_embedded_reference_becomes_text() -> None:
    assert fill("id-${n}", {"n": 5}) == "id-5"


def test_filled_value_is_not_expanded_again() -> None:
    assert fill("${a}", {"a": "${b}", "b": "secret"}) == "${b}"


def test_path_values_cannot_change_the_shape_of_the_path() -> None:
    assert fill_path("/p/${id}/r", {"id": "//evil.example/?a=b#c"}) == (
        "/p/%2F%2Fevil.example%2F%3Fa%3Db%23c/r"
    )


def test_references_are_found_at_any_depth() -> None:
    assert references({"a": [{"b": "x${one}y${two}"}], "${three}": 1}) == {"one", "two", "three"}
