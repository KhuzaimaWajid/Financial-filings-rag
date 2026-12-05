from app.ingest.parser import Block, approx_tokens, clean_cells, normalize_text, parse_html
from tests.helpers import sample_10k_html


def texts(blocks, kind="paragraph"):
    return [b.text for b in blocks if b.kind == kind]


def test_normalize_text_handles_nbsp_quotes_and_zero_width():
    assert normalize_text("The\xa0Company’s  “best”​ year") == 'The Company\'s "best" year'


def test_clean_cells_glues_currency_and_closing_cells():
    assert clean_cells(["Widgets", "$", "391,035", "", "$", "383,285"]) == ["Widgets", "$391,035", "$383,285"]
    assert clean_cells(["Loss", "(1,200", ")", "12.5", "%"]) == ["Loss", "(1,200)", "12.5%"]
    assert clean_cells(["", "  ", "\xa0"]) == []


def test_hidden_ixbrl_header_and_styles_are_dropped():
    blocks = parse_html(sample_10k_html())
    joined = " ".join(b.text for b in blocks)
    assert "HIDDEN-SECRET" not in joined
    assert "color:red" not in joined


def test_paragraph_boundaries_and_inline_joining():
    blocks = parse_html(sample_10k_html())
    paras = texts(blocks)
    # <br/> splits; adjacent inline spans are joined like a browser would
    assert "Acme designs and sells widgets worldwide." in paras
    assert any(p.startswith("The Company's products include") for p in paras)
    assert "Item 1A. Risk Factors" in paras  # two spans + nbsp -> one heading line


def test_running_headers_page_numbers_and_toc_label_removed():
    blocks = parse_html(sample_10k_html())
    joined = "\n".join(b.text for b in blocks)
    assert "Form 10-K |" not in joined
    assert "Table of Contents" not in texts(blocks)
    assert "PART I" not in texts(blocks)


def test_toc_table_is_dropped():
    blocks = parse_html(sample_10k_html())
    assert not any("Business | 3" in b.text for b in blocks)


def test_real_table_is_kept_whole_with_cleaned_cells_and_caption():
    blocks = parse_html(sample_10k_html())
    tables = [b for b in blocks if b.kind == "table"]
    assert len(tables) == 1
    t = tables[0]
    assert t.caption == "Net sales by category"
    assert t.rows == (
        ("2025", "2024"),
        ("Widgets", "$391,035", "$383,285"),
        ("Gadgets", "(1,200)", "12.5%"),
    )
    assert t.text.splitlines()[1] == "Widgets | $391,035 | $383,285"


def test_single_cell_and_single_column_tables_become_text():
    html = """<body><table><tr><td>Boxed paragraph of real prose.</td></tr></table>
    <table><tr><td>First bullet</td></tr><tr><td>Second bullet</td></tr></table></body>"""
    blocks = parse_html(html)
    assert [b.kind for b in blocks] == ["paragraph"] * 3
    assert blocks[2].text == "Second bullet"


def test_item_heading_laid_out_as_table_becomes_a_paragraph():
    html = "<body><table><tr><td>Item 1A.</td><td>Risk Factors</td></tr></table></body>"
    blocks = parse_html(html)
    assert blocks == [Block.paragraph("Item 1A. Risk Factors")]


def test_nested_tables_do_not_duplicate_rows():
    html = """<body><table><tr><td>Outer</td><td><table><tr><td>Inner</td><td>1</td></tr></table></td></tr>
    <tr><td>Row2</td><td>2</td></tr></table></body>"""
    blocks = parse_html(html)
    tables = [b for b in blocks if b.kind == "table"]
    assert len(tables) == 1
    assert tables[0].text.count("Row2") == 1


def test_repeated_none_is_not_treated_as_a_page_header():
    html = "<body>" + "".join("<p>None.</p><p>Some real content line number %d here.</p>" % i for i in range(6)) + "</body>"
    paras = texts(parse_html(html))
    assert paras.count("None.") == 6


def test_deeply_nested_markup_does_not_hit_recursion_limit():
    depth = 1500
    html = "<body>" + "<div>" * depth + "deep text" + "</div>" * depth + "</body>"
    assert texts(parse_html(html)) == ["deep text"]


def test_approx_tokens_counts_words_and_punctuation():
    assert approx_tokens("Net sales were $1,234.5 million.") == 11


def test_caption_line_is_moved_into_the_table_not_kept_as_a_stub_paragraph():
    html = (
        "<html><body><p>Item 8. Financial Statements</p>"
        "<div>Consolidated statements of operations (in millions)</div>"
        "<table><tr><td>Item</td><td>2025</td></tr><tr><td>Revenue</td><td>5</td></tr></table></body></html>"
    )
    blocks = parse_html(html)
    table = next(b for b in blocks if b.kind == "table")
    assert table.caption == "Consolidated statements of operations (in millions)"
    assert not any(b.kind == "paragraph" and b.text == table.caption for b in blocks)


def test_a_sentence_before_a_table_is_a_caption_but_also_stays_as_prose():
    html = (
        "<html><body><p>Item 7. MD&A</p><div>Net sales rose 6% in 2025.</div>"
        "<table><tr><td>Item</td><td>2025</td></tr><tr><td>Sales</td><td>5</td></tr></table></body></html>"
    )
    blocks = parse_html(html)
    assert next(b for b in blocks if b.kind == "table").caption == "Net sales rose 6% in 2025."
    assert any(b.kind == "paragraph" and b.text == "Net sales rose 6% in 2025." for b in blocks)
