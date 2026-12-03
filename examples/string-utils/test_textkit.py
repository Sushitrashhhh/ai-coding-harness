from textkit import slugify, title_case, truncate, word_count


def test_slugify():
    assert slugify("Hello, World!  ") == "hello-world"
    assert slugify("  Already-a-slug ") == "already-a-slug"


def test_title_case():
    assert title_case("the lord of the rings") == "The Lord of the Rings"
    assert title_case("war and peace") == "War and Peace"


def test_word_count():
    assert word_count("one  two   three") == 3
    assert word_count("") == 0


def test_truncate():
    assert truncate("hello", 5) == "hello"
    assert truncate("hello world", 8) == "hello..."
    assert len(truncate("abcdefghij", 6)) == 6
