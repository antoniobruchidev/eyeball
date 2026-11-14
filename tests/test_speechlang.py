from eyeball import speechlang


def test_detects_italian():
    assert speechlang.detect("Ho aggiornato il file e adesso i test passano tutti.") == "it"


def test_detects_english():
    assert speechlang.detect("I have updated the file and now all of the tests pass.") == "en"


def test_detects_the_other_languages():
    assert speechlang.detect("He actualizado el archivo y ahora todas las pruebas pasan.") == "es"
    assert speechlang.detect("J'ai mis à jour le fichier et maintenant les tests passent.") == "fr"
    assert speechlang.detect("Ich habe die Datei aktualisiert und jetzt laufen alle Tests.") == "de"
    assert speechlang.detect("Eu atualizei o arquivo e agora os testes passam todos.") == "pt"


def test_mixed_italian_with_english_terms_is_italian():
    assert speechlang.detect("ho fatto il merge del branch e poi la review") == "it"


def test_too_short_is_none():
    assert speechlang.detect("OK.") is None
    assert speechlang.detect("") is None


def test_short_sentence_takes_reply_language():
    segs = [{"kind": "speak", "text": "Ho finito il lavoro e adesso tocca a te."},
            {"kind": "speak", "text": "OK."}]
    assert [s["language"] for s in speechlang.tag(segs)] == ["it", "it"]


def test_no_detection_adds_no_key():
    segs = [{"kind": "speak", "text": "OK."}, {"kind": "speak", "text": "Yes."}]
    assert all("language" not in s for s in speechlang.tag(segs))


def test_code_segment_keeps_lang_and_gets_no_language():
    segs = [{"kind": "speak", "text": "Ho aggiornato il file e adesso i test passano tutti."},
            {"kind": "code", "n": 1, "lang": "python", "text": "x = 1"}]
    out = speechlang.tag(segs)
    assert out[0]["language"] == "it"
    assert out[1] == {"kind": "code", "n": 1, "lang": "python", "text": "x = 1"}
