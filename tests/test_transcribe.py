from vlogkit.analysis.transcribe import Segment, whisper_cmd


def test_whisper_cmd_music_options():
    cmd = whisper_cmd("wc", "m.bin", "a.wav", "out", "zh", beam=5, no_context=True, prompt="提示")
    assert cmd[:5] == ["wc", "-m", "m.bin", "-l", "zh"]
    assert cmd[cmd.index("-bs") : cmd.index("-bs") + 2] == ["-bs", "5"]
    assert cmd[cmd.index("-mc") : cmd.index("-mc") + 2] == ["-mc", "0"]
    assert cmd[-2:] == ["--prompt", "提示"]
    plain = whisper_cmd("wc", "m.bin", "a.wav", "out", "tr")
    assert "-bs" not in plain and "-mc" not in plain and "--prompt" not in plain


def test_chinese_credit_hallucinations_are_flagged():
    for text in (
        "中文字幕:YK",
        "字幕志愿者 李宗盛",
        "优优独播剧场——YoYo Television Series Exclusive",
    ):
        assert Segment(0, 2, text).suspicious, text
    assert not Segment(0, 2, "拜拜武汉").suspicious
    # capital dotted İ used to lower to "i" + combining dot and slip through
    assert Segment(0, 2, "İzlediğiniz için teşekkür ederim.").suspicious
    assert Segment(0, 2, "SUBTITLES BY THE AMARA.ORG COMMUNITY").suspicious
