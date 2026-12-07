from vlogkit import prompts


def test_guide_structure():
    g = prompts.load()
    assert [k for k, _ in g.skeleton] == [
        "KLASÖR",
        "KONU",
        "HEDEF",
        "KAYNAK",
        "TARZ",
        "KISITLAR",
        "SÜREÇ",
    ]
    assert [s.id for s in g.stages] == [
        "kesif",
        "short",
        "uzun",
        "revizyon",
        "ucb",
        "yayin",
        "sistem",
    ]
    assert sum(len(s.prompts) for s in g.stages) >= 19
    assert len(g.addons) >= 10
    assert g.meta["artifact"].startswith("https://claude.ai/artifact/")


def test_every_prompt_is_complete():
    for st in prompts.load().stages:
        for p in st.prompts:
            assert p.code.startswith(prompts.STAGE_CODE[st.id]), p.code
            assert p.text.strip(), p.code
            assert p.when, p.code


def test_a_bulleted_what_claude_does_is_kept(tmp_path):
    md = """# Rehber

<!-- meta: vlogkit=0; updated=2026-11-02; artifact=https://claude.ai/artifact/X -->

## Prompt'lar {#promptlar}

### 3B animasyon {#ucb}

#### Tek satır

Ne zaman: Şimdi.

```text
Yap.
```

Claude ne yapar: Tek cümlede anlatır.

#### Maddeli

Ne zaman: Sonra.

```text
Yap.
```

Claude ne yapar:
- Birinci madde.
- İkinci madde.

Varyasyonlar:
- Başka türlü yap.
"""
    (ucb,) = prompts.parse_prompts(md.splitlines())
    one, many = ucb.prompts
    assert one.does == "Tek cümlede anlatır." and one.does_items == []
    assert many.does == "" and many.does_items == ["Birinci madde.", "İkinci madde."]
    assert many.variations == ["Başka türlü yap."]  # the bullets stay apart
    # the real guide's 3D cards are written this way, so the page must show them
    assert prompts.load().prompt("B2").does_items


def test_lookup_and_placeholders():
    g = prompts.load()
    s1 = g.prompt("S1")
    assert "kackar-short01 v1" in s1.text
    assert "<klasör>" in prompts.placeholders(s1.text)
    js = g.to_json()
    assert js["stages"][0]["prompts"][0]["code"] == "K1"
