import os
import re
import shutil
import stat


class FilenameManager:
    """파일/폴더 이름 작업을 계획(plan)하고 적용(apply)하는 유틸리티.

    plan_* 메서드는 실제 파일을 건드리지 않고 변경 목록만 반환한다.
    변경 항목 형식:
        {"type": "delete", "src": 경로}
        {"type": "rename", "src": 경로, "dst": 경로}
        {"type": "move",   "src": 경로, "dst": 경로}
        {"type": "rmdir",  "src": 경로}
    """

    TRASH_EXTENSIONS = (".txt", ".url")
    VIDEO_EXTENSIONS = {
        ".mp4", ".mkv", ".avi", ".mov", ".wmv", ".flv", ".webm",
        ".m4v", ".ts", ".m2ts", ".mpg", ".mpeg", ".3gp", ".ogv",
    }
    SHEET_EXTENSIONS = (".jpg", ".jpeg", ".png", ".bmp", ".webp")

    # ---------- 계획(plan) ----------

    @staticmethod
    def plan_remove_files(folder_path, word):
        """이름에 word가 포함된 모든 파일 삭제 계획."""
        changes = []
        if not folder_path or not word:
            return changes
        for root, _dirs, files in os.walk(folder_path):
            for name in files:
                if word in name:
                    changes.append({"type": "delete", "src": os.path.join(root, name)})
        return changes

    @staticmethod
    def plan_remove_by_extension(folder_path, extensions=TRASH_EXTENSIONS):
        """지정 확장자 파일 전체 삭제 계획."""
        changes = []
        if not folder_path:
            return changes
        for root, _dirs, files in os.walk(folder_path):
            for name in files:
                if name.lower().endswith(extensions):
                    changes.append({"type": "delete", "src": os.path.join(root, name)})
        return changes

    @staticmethod
    def plan_remove_small_files(folder_path, size_kb):
        """지정 크기(KB) 미만 파일 전체 삭제 계획."""
        changes = []
        if not folder_path:
            return changes
        try:
            limit = float(size_kb) * 1024
        except (TypeError, ValueError):
            return changes
        if limit <= 0:
            return changes
        for root, _dirs, files in os.walk(folder_path):
            for name in files:
                path = os.path.join(root, name)
                try:
                    if os.path.getsize(path) < limit:
                        changes.append({"type": "delete", "src": path})
                except OSError:
                    pass
        return changes

    @staticmethod
    def plan_replace(folder_path, old, new):
        """파일명·폴더명에서 old → new 치환 계획.

        하위 폴더부터(bottom-up) 처리해서 상위 폴더명이 먼저 바뀌어
        경로가 깨지는 문제를 방지한다.
        """
        changes = []
        if not folder_path or not old:
            return changes
        taken = set()
        for root, dirs, files in os.walk(folder_path, topdown=False):
            for name, sheets in FilenameManager._groups(files):
                FilenameManager._plan_group(root, name, sheets, root, name.replace(old, new),
                                            "rename", changes, taken)
            for name in dirs:
                FilenameManager._plan_rename(root, name, name.replace(old, new), changes, taken)
        return changes

    @staticmethod
    def plan_uppercase(folder_path):
        """파일명·폴더명 전부 대문자로 바꾸는 계획."""
        changes = []
        if not folder_path:
            return changes
        taken = set()
        for root, dirs, files in os.walk(folder_path, topdown=False):
            for name, sheets in FilenameManager._groups(files):
                FilenameManager._plan_group(root, name, sheets, root, name.upper(),
                                            "rename", changes, taken)
            for name in dirs:
                FilenameManager._plan_rename(root, name, name.upper(), changes, taken)
        return changes

    @staticmethod
    def plan_seven_digits(folder_path, prefix):
        """파일명에 포함된 7자리 숫자를 찾아 '접두어+숫자.확장자'로 정규화하는 계획."""
        changes = []
        if not folder_path:
            return changes
        taken = set()
        for root, _dirs, files in os.walk(folder_path):
            for name, sheets in FilenameManager._groups(files):
                match = re.search(r"\b\d{7}\b", name)
                if not match:
                    continue
                extension = os.path.splitext(name)[1]
                new_name = f"{prefix}{match.group()}{extension}"
                FilenameManager._plan_group(root, name, sheets, root, new_name,
                                            "rename", changes, taken)
        return changes

    @staticmethod
    def plan_flatten(folder_path):
        """파일 1개만 들어 있는 폴더의 파일을 상위로 올리고 빈 폴더를 지우는 계획."""
        changes = []
        if not folder_path:
            return changes
        taken = set()
        for root, dirs, files in os.walk(folder_path, topdown=False):
            if os.path.normcase(root) == os.path.normcase(folder_path):
                continue
            groups = FilenameManager._groups(files)
            if len(groups) == 1 and not dirs:
                name, sheets = groups[0]
                FilenameManager._plan_group(root, name, sheets, os.path.dirname(root),
                                            name, "move", changes, taken)
                changes.append({"type": "rmdir", "src": root})
        return changes

    @staticmethod
    def plan_collect_files(folder_path, dest_folder):
        """입력 폴더를 재귀 탐색해 모든 파일을 출력 폴더 한곳으로 모으고,
        비게 된 하위 폴더를 삭제하는 계획."""
        changes = []
        if not folder_path or not dest_folder:
            return changes
        dest_norm = os.path.normcase(os.path.abspath(dest_folder))
        taken = set()
        for root, _dirs, files in os.walk(folder_path):
            # 이미 출력 폴더 바로 안에 있는 파일은 옮길 필요 없음
            if os.path.normcase(os.path.abspath(root)) == dest_norm:
                continue
            for name, sheets in FilenameManager._groups(files):
                FilenameManager._plan_group(root, name, sheets, dest_folder, name,
                                            "move", changes, taken)
        moved = {os.path.normcase(os.path.abspath(c["src"])) for c in changes}
        FilenameManager._plan_removable_dirs(folder_path, moved, dest_norm, changes)
        return changes

    @staticmethod
    def plan_remove_empty_dirs(folder_path):
        """빈 하위 폴더 전체 삭제 계획 (빈 폴더만 담고 있는 폴더 포함)."""
        changes = []
        if not folder_path:
            return changes
        FilenameManager._plan_removable_dirs(folder_path, frozenset(), None, changes)
        return changes

    # ---------- 적용(apply) ----------

    @staticmethod
    def apply(changes, history=None):
        """계획된 변경 목록을 순서대로 적용. (성공 건수, 오류 목록) 반환."""
        done = 0
        errors = []
        failed = set()
        for change in changes:
            try:
                kind = change["type"]
                if kind == "delete":
                    try:
                        os.remove(change["src"])
                    except PermissionError:
                        # 읽기 전용 파일이면 속성 해제 후 재시도
                        os.chmod(change["src"], stat.S_IWRITE)
                        os.remove(change["src"])
                elif kind in ("rename", "move"):
                    src, dst = change["src"], change["dst"]
                    if change.get("video") in failed:
                        raise OSError("영상 이동 실패로 연관 파일을 건너뛰었습니다.")
                    is_folder = os.path.isdir(src)
                    if os.path.normcase(src) != os.path.normcase(dst) and os.path.lexists(dst):
                        raise FileExistsError(f"미리보기 후 대상이 생겼습니다: {dst}")
                    if kind == "rename":
                        os.rename(src, dst)
                    else:
                        dst = shutil.move(src, dst)
                    if history is not None:
                        history.append({
                            "src": os.path.abspath(src), "dst": os.path.abspath(dst),
                            "kind": "directory" if is_folder else "file",
                        })
                elif kind == "rmdir":
                    os.rmdir(change["src"])
                done += 1
            except OSError as exc:
                failed.add(change["src"])
                errors.append(f"{change['src']}: {exc}")
        return done, errors

    # ---------- 내부 도우미 ----------

    @classmethod
    def _groups(cls, files):
        """영상명과 명확히 연결되는 시트 및 시간표만 영상에 묶는다."""
        names = {os.path.normcase(f): f for f in files}
        stems = {}
        for name in files:
            stem, ext = os.path.splitext(name)
            if ext.lower() in cls.VIDEO_EXTENSIONS:
                stems.setdefault(os.path.normcase(stem), []).append(name)
        sheets = {}
        paired = set()
        for stem, videos in stems.items():
            for video in videos:
                # foo.mp4_index.jpg always names a particular video. foo_index.jpg
                # is ambiguous if both foo.mp4 and foo.mkv are present.
                prefixes = [(os.path.normcase(video), True)]
                if len(videos) == 1:
                    prefixes.append((stem, False))
                for prefix, with_ext in prefixes:
                    for ext in cls.SHEET_EXTENSIONS:
                        key = prefix + "_index" + ext
                        if key not in names or names[key] in paired:
                            continue
                        for companion in (key, key + ".json"):
                            if companion in names:
                                original = names[companion]
                                paired.add(original)
                                sheets.setdefault(video, []).append(
                                    (original, with_ext, original[len(prefix):])
                                )
        return [(name, sheets.get(name, [])) for name in files if name not in paired]

    @staticmethod
    def _plan_group(root, name, sheets, dest, target, operation, changes, taken):
        """대상 경로 중 하나라도 겹치면 영상과 시트에 같은 번호를 붙인다."""
        if operation == "rename":
            target = target.strip()
            if not target or target == name:
                return
        base, ext = os.path.splitext(target)
        original_stem = os.path.join(root, os.path.splitext(name)[0])
        bare_sheet = any(not with_ext for _, with_ext, _ in sheets)
        i = 0
        while True:
            stem = f"{base}_{i}" if i else base
            # Collecting different video formats under one stem would make
            # a bare <stem>_index.jpg ambiguous. Keep the stem unique.
            if bare_sheet and any(
                os.path.normcase(os.path.join(dest, stem + other)) in taken
                or os.path.lexists(os.path.join(dest, stem + other))
                for other in FilenameManager.VIDEO_EXTENSIONS if other != ext.lower()
            ):
                i += 1
                continue
            # The video arriving second may not have any sheets of its own.
            if (not bare_sheet and ext.lower() in FilenameManager.VIDEO_EXTENSIONS
                    and os.path.normcase(os.path.join(dest, stem)) != os.path.normcase(original_stem)
                    and any(
                        os.path.normcase(os.path.join(dest, stem + "_index" + suffix)) in taken
                        or os.path.lexists(os.path.join(dest, stem + "_index" + suffix))
                        for suffix in FilenameManager.SHEET_EXTENSIONS
                    )):
                i += 1
                continue
            pairs = [(name, stem + ext)] + [
                (original, stem + (ext if with_ext else "") + suffix)
                for original, with_ext, suffix in sheets
            ]
            paths = [(os.path.join(root, old), os.path.join(dest, new)) for old, new in pairs]
            if all(os.path.normcase(dst) not in taken and (
                os.path.normcase(src) == os.path.normcase(dst) or not os.path.lexists(dst)
            ) for src, dst in paths):
                break
            i += 1
        for src, dst in paths:
            taken.add(os.path.normcase(dst))
            if src != dst:
                change = {"type": operation, "src": src, "dst": dst}
                if src != paths[0][0]:
                    change["video"] = paths[0][0]
                changes.append(change)

    @staticmethod
    def _plan_rename(root, old_name, new_name, changes, taken):
        new_name = new_name.strip()
        # 치환 결과가 빈 이름이면 건너뛴다 (예: 단어 제거로 이름 전체가 사라지는 경우)
        if not new_name or new_name == old_name:
            return
        src = os.path.join(root, old_name)
        dst = os.path.join(root, new_name)
        # 대소문자만 바뀌는 경우는 Windows에서 자기 자신과 충돌로 보이므로 그대로 허용
        if os.path.normcase(dst) != os.path.normcase(src):
            dst = FilenameManager._avoid_collision(dst, taken)
        taken.add(os.path.normcase(dst))
        changes.append({"type": "rename", "src": src, "dst": dst})

    @staticmethod
    def _plan_removable_dirs(folder_path, moved, protect_norm, changes):
        """이동(moved) 적용 후 비게 되는 하위 폴더의 rmdir 계획을 changes에 추가.

        protect_norm(출력 폴더)과 그 상위 폴더는 보존한다.
        bottom-up 순회라 깊은 폴더가 먼저 삭제된다.
        """
        base_norm = os.path.normcase(os.path.abspath(folder_path))
        removable = set()
        for root, dirs, files in os.walk(folder_path, topdown=False):
            norm = os.path.normcase(os.path.abspath(root))
            if norm == base_norm:
                continue
            if protect_norm and (
                norm == protect_norm or protect_norm.startswith(norm + os.sep)
            ):
                continue
            files_gone = all(
                os.path.normcase(os.path.abspath(os.path.join(root, f))) in moved
                for f in files
            )
            dirs_gone = all(
                os.path.normcase(os.path.abspath(os.path.join(root, d))) in removable
                for d in dirs
            )
            if files_gone and dirs_gone:
                removable.add(norm)
                changes.append({"type": "rmdir", "src": root})

    @staticmethod
    def _avoid_collision(dst, taken):
        if not os.path.exists(dst) and os.path.normcase(dst) not in taken:
            return dst
        base, ext = os.path.splitext(dst)
        counter = 1
        while True:
            candidate = f"{base}_{counter}{ext}"
            if not os.path.exists(candidate) and os.path.normcase(candidate) not in taken:
                return candidate
            counter += 1
