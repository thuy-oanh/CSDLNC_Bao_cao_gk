import eduhub_core as core


def test_guess_resource_type_pdf():
    assert core.guess_resource_type("tail_lieu.pdf") == "pdf"


def test_guess_resource_type_case_insensitive():
    assert core.guess_resource_type("tail_lieu.PDF") == core.guess_resource_type("tail_lieu.pdf")


def test_guess_resource_type_unknown_extension():
    assert core.guess_resource_type("tail_lieu.xyz_unknown") == "file"


def test_guess_mime_pdf():
    assert core.guess_mime("tail_lieu.pdf") == "application/pdf"


def test_guess_mime_case_insensitive():
    assert core.guess_mime("tail_lieu.PDF") == core.guess_mime("tail_lieu.pdf")


def test_guess_mime_unknown_extension():
    assert core.guess_mime("tail_lieu.xyz_unknown") == "application/octet-stream"


def test_parse_tags_string():
    assert core.parse_tags("Newton, lực hấp dẫn,newton") == [
        "newton", "lực hấp dẫn"
    ]


def test_parse_tags_list():
    assert core.parse_tags([" PDF ", "PPTX", "pdf", "SRT"]) == [
        "pdf", "pptx", "srt"
    ]


def test_parse_tags_empty_values():
    assert core.parse_tags(None) == []
    assert core.parse_tags("") == []
    assert core.parse_tags([]) == []


def test_is_uuid_valid():
    assert core.is_uuid("959e7c36-7436-4cb1-9d0a-f93e01bbddfd") is True


def test_is_uuid_uppercase():
    assert core.is_uuid("959E7C36-7436-4CB1-9D0A-F93E01BBDDFD") is True


def test_is_uuid_invalid():
    assert core.is_uuid("not-a-uuid") is False
    assert core.is_uuid("") is False


def test_upload_result_ok_property():
    result = core.UploadResult(status="created", message="OK")
    assert result.ok is True

    duplicate = core.UploadResult(status="duplicate", message="Duplicate")
    assert duplicate.ok is False


def test_download_result_intact_property():
    result = core.DownloadResult(status="ok", message="OK")
    assert result.intact is True

    corrupted = core.DownloadResult(status="corrupted", message="Corrupted")
    assert corrupted.intact is False


def test_delete_result_ok_property():
    result = core.DeleteResult(
        status="deleted",
        message="Deleted",
        resource_id="959e7c36-7436-4cb1-9d0a-f93e01bbddfd"
    )
    assert result.ok is True

    partial = core.DeleteResult(
        status="partial",
        message="Partial",
        resource_id="959e7c36-7436-4cb1-9d0a-f93e01bbddfd"
    )
    assert partial.ok is False
