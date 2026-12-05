from journofinder.textutil import (
    is_low_quality_source,
    is_wire_source,
    looks_like_person,
    host_of,
    normalize_author_name,
)


def test_normalize_author_name():
    assert normalize_author_name("By Sarah Perez") == "sarah perez"
    assert normalize_author_name("  Sarah   Perez  ") == "sarah perez"
    assert normalize_author_name("written by Markus Kasanmascheff") == "markus kasanmascheff"
    assert normalize_author_name("") == ""


def test_looks_like_person():
    assert looks_like_person("Sarah Perez")
    assert looks_like_person("Markus Kasanmascheff")
    # institutions, single words and names with digits are not people
    assert not looks_like_person("Editorial Team")
    assert not looks_like_person("Staff")
    assert not looks_like_person("Admin")
    assert not looks_like_person("Newsroom")
    assert not looks_like_person("Bot 9000")
    assert not looks_like_person("Reuters")  # single word


def test_is_low_quality_source():
    assert is_low_quality_source("https://togel-gacor.com/x", "")
    assert is_low_quality_source("https://x.com/p", "Situs Slot88 Terbaik")
    assert not is_low_quality_source("https://techcrunch.com/2026/06/04/foo", "Apple approves Poke")


def test_is_wire_source():
    assert is_wire_source("prnewswire.com")
    assert is_wire_source(None, "https://www.businesswire.com/news/x")
    assert not is_wire_source("techcrunch.com", "https://techcrunch.com/x")


def test_host_of_keeps_leading_w():
    assert host_of("https://www.wired.com/story/x") == "wired.com"
    assert host_of("https://wired.com/story/x") == "wired.com"


def test_clean_byline_and_non_person_bylines():
    from journofinder.textutil import clean_byline
    assert clean_byline("Cristina Criddle in San Francisco") == "Cristina Criddle"
    assert clean_byline("Parmy Olson Bloomberg View", "Bloomberg") == "Parmy Olson"
    assert clean_byline("By Jane Doe") == "Jane Doe"
    assert looks_like_person("José Álvarez-Núñez")
    assert looks_like_person("Mary O'Neil")
    assert not looks_like_person("Tiwen NewsEditorial")
    assert not looks_like_person("Tlines 编辑部")
    assert not looks_like_person("Claude без воды")
    assert not looks_like_person("Analytics DeepLearning.AI")
    assert looks_like_person("J.R. Smith")


def test_desk_and_site_bylines():
    from journofinder.textutil import is_outlet_name
    for junk in ("Equipo Ecosistema Startup", "Redação iMasters", "Post author By", "The Glonce editors",
                 "BigGo Finance", "Die nullbot-Redaktion", "Hermes Agent"):
        assert not looks_like_person(junk), junk
    assert is_outlet_name("Context Window", "contextwindow.today")
    assert not is_outlet_name("Will Knight", "wired.com")
