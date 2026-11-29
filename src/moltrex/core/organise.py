# SPDX-License-Identifier: GPL-3.0-or-later
"""Auto-organise: which per-type folder a finished file goes into (D30).

Pure rules, shared by every backend. A backend resolves the final name, asks
`OrganiseRules.folder_for(name)` and puts the file in that subfolder of the download folder.
The extension lists are user-editable in settings.toml's `[organise]` table; the folder
names are fixed for now (they get translated with the rest of the UI).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from moltrex.core.filenames import split_ext

OTHER = "Other"

#: settings key -> folder name, in priority order: an extension listed twice goes to the
#: first category that lists it.
FOLDERS: dict[str, str] = {
    "videos": "Videos",
    "music": "Music",
    "pictures": "Pictures",
    "documents": "Documents",
    "archives": "Archives",
    "programs": "Programs",
    "disk_images": "Disk images",
    "models": "Models",
}

#: Every category a download can be in, as `key -> folder name`: the sorted folders plus
#: "other" for whatever matches none. The keys are what the UI and `CoreAPI.add` speak.
CATEGORIES: dict[str, str] = {**FOLDERS, "other": OTHER}
_CATEGORY_OF_FOLDER = {folder: key for key, folder in CATEGORIES.items()}

#: The defaults, as the user sees them in settings.toml: space-separated, no dots.
DEFAULT_EXTENSIONS: dict[str, str] = {
    "videos": "mp4 mkv webm avi mov wmv flv m4v mpg mpeg 3gp ts m2ts ogv",
    "music": "mp3 flac ogg oga opus m4a aac wav wma aiff ape mka",
    "pictures": "jpg jpeg png gif webp avif heic heif bmp tif tiff svg ico psd xcf kra "
    "cr2 cr3 nef arw dng",
    "documents": "pdf doc docx odt rtf txt md epub mobi azw3 djvu xls xlsx ods csv ppt pptx odp",
    "archives": "zip rar 7z tar gz tgz bz2 tbz2 xz txz zst lz lzma cab "
    "tar.gz tar.xz tar.bz2 tar.zst",
    "programs": "rpm deb appimage flatpakref flatpak snap run sh exe msi msix apk jar",
    "disk_images": "iso img qcow2 vdi vmdk vhd vhdx dmg",
    "models": "safetensors gguf ggml ckpt pt pth onnx tflite h5 keras",
}


@dataclass(frozen=True, slots=True)
class OrganiseRules:
    """Extension (lower case, no leading dot) -> folder name. Anything else goes to "Other"."""

    by_extension: Mapping[str, str]

    @classmethod
    def from_lists(cls, lists: Mapping[str, str]) -> OrganiseRules:
        """From the settings' strings ("mp4 mkv .webm, avi"): whitespace or commas, any case,
        dots optional. Unknown keys are ignored; the first category to list an extension wins."""
        by_extension: dict[str, str] = {}
        for key, folder in FOLDERS.items():
            for raw in lists.get(key, "").replace(",", " ").split():
                by_extension.setdefault(raw.strip(".").lower(), folder)
        by_extension.pop("", None)
        return cls(by_extension)

    def folder_for(self, name: str) -> str:
        """`"Fedora.iso"` -> "Disk images", `"linux.tar.gz"` -> "Archives" (the whole double
        extension first, then its last part), `"README"` -> "Other"."""
        ext = split_ext(name)[1].lower().lstrip(".")
        if not ext:
            return OTHER
        return self.by_extension.get(ext) or self.by_extension.get(ext.rsplit(".", 1)[-1], OTHER)

    def category_for(self, name: str) -> str:
        """The category key for a file name: `"Fedora.iso"` -> "disk_images", `"README"` ->
        "other". The same rule as `folder_for`, in the words the UI filters by."""
        return _CATEGORY_OF_FOLDER[self.folder_for(name)]


DEFAULT_RULES = OrganiseRules.from_lists(DEFAULT_EXTENSIONS)
