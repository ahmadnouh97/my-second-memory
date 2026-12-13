import pytest

from app.services.chunking import chunk_text


def words(prefix, count):
    return " ".join(f"{prefix}{i}" for i in range(count))


def test_empty_text_has_no_chunks():
    assert chunk_text("", 500, 50) == []
    assert chunk_text(" \n\n ", 500, 50) == []


def test_short_text_is_one_chunk():
    chunks = chunk_text("# Title\n\nOne paragraph.", 500, 50)
    assert [(c.index, c.heading) for c in chunks] == [(0, "Title")]
    assert chunks[0].text == "# Title\n\nOne paragraph."


def test_headings_start_chunks_and_record_their_path():
    text = f"# Guide\n\n{words('a', 40)}\n\n## Install\n\n{words('b', 40)}\n\n# Usage\n\n{words('c', 40)}"
    chunks = chunk_text(text, 500, 50)
    assert [c.heading for c in chunks] == ["Guide", "Guide > Install", "Usage"]
    assert chunks[1].text.startswith("## Install")
    assert "a39" not in chunks[1].text  # no overlap across a heading boundary


def test_tiny_sections_are_merged():
    chunks = chunk_text("## One\n\nshort.\n\n## Two\n\nalso short.", 500, 50)
    assert len(chunks) == 1
    assert "also short." in chunks[0].text


@pytest.mark.parametrize("size,overlap", [(100, 0), (300, 50), (1000, 500)])
def test_size_limit_holds_and_no_words_are_lost(size, overlap):
    paragraphs = [words(f"p{n}w", 5 + 37 * n % 90) for n in range(20)]
    chunks = chunk_text("\n\n".join(paragraphs), size, overlap)
    assert all(len(c.text) <= size for c in chunks)
    assert [c.index for c in chunks] == list(range(len(chunks)))
    found = set(" ".join(c.text for c in chunks).split())
    assert found == set(" ".join(paragraphs).split())


def test_overlap_repeats_the_end_of_the_previous_chunk():
    text = "\n\n".join(words(f"p{n}w", 30) for n in range(4))
    first, second = chunk_text(text, 300, 60)[:2]
    carried = second.text.split("\n\n")[0]
    assert carried and len(carried) <= 60
    assert first.text.endswith(carried)
    assert carried.split()[0] in first.text.split()  # starts on a whole word


def test_zero_overlap_repeats_nothing():
    text = "\n\n".join(words(f"p{n}w", 30) for n in range(4))
    tokens = " ".join(c.text for c in chunk_text(text, 300, 0)).split()
    assert len(tokens) == len(set(tokens))


def test_one_unbroken_string_is_still_cut():
    chunks = chunk_text("x" * 1000, 200, 0)
    assert all(len(c.text) <= 200 for c in chunks)
    assert "".join(c.text for c in chunks) == "x" * 1000


def test_long_paragraph_prefers_sentence_ends():
    text = " ".join(f"Sentence number {i} ends here." for i in range(30))
    assert all(c.text.endswith(".") for c in chunk_text(text, 200, 0))


def test_hash_comment_inside_code_fence_is_not_a_heading():
    chunks = chunk_text("# Setup\n\n```bash\n# install it\n\npip install x\n```", 500, 0)
    assert [c.heading for c in chunks] == ["Setup"]
    assert "# install it\n\npip install x" in chunks[0].text


def test_arabic_text_is_kept():
    text = "# مقدمة\n\n" + "هذه جملة عربية قصيرة. " * 40
    chunks = chunk_text(text, 200, 40)
    assert chunks[0].heading == "مقدمة"
    assert all(len(c.text) <= 200 for c in chunks)


@pytest.mark.parametrize("size,overlap", [(50, 0), (500, -1), (500, 251)])
def test_invalid_configuration_is_rejected(size, overlap):
    with pytest.raises(ValueError):
        chunk_text("text", size, overlap)
