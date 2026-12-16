"""既存ファイルを上書きしないファイル移動。"""
from __future__ import annotations

import errno
import os
import shutil
import uuid


class DestinationExists(FileExistsError):
    pass


def _same_path_ignoring_case(src: str, dst: str) -> bool:
    return os.path.normcase(os.path.abspath(src)) == os.path.normcase(os.path.abspath(dst))


def _copy_then_delete(src: str, dst: str) -> None:
    """別ボリュームへの移動。排他作成でコピーし、サイズ一致を確認してから元を消す。"""
    created = False
    try:
        with open(src, "rb") as fi, open(dst, "xb") as fo:
            created = True
            shutil.copyfileobj(fi, fo)
        shutil.copystat(src, dst)
        if os.path.getsize(src) != os.path.getsize(dst):
            raise OSError(f"コピー後のサイズが一致しません: {dst}")
    except FileExistsError as e:
        raise DestinationExists(dst) from e
    except BaseException:
        if created and os.path.exists(dst):
            os.remove(dst)  # 途中まで書いた移動先だけを消す。元ファイルは残る。
        raise
    os.remove(src)


def safe_move(src: str, dst: str) -> None:
    """src を dst へ移動する。dst が存在する場合は DestinationExists を送出し、何も変更しない。"""
    if not os.path.isfile(src):
        raise FileNotFoundError(src)
    if _same_path_ignoring_case(src, dst):
        if src == dst:
            return
        # 大文字小文字だけの変更 (Windows で同一ファイル扱い) は一時名を経由する
        tmp = os.path.join(os.path.dirname(src), f".fileflow-{uuid.uuid4().hex}.tmp")
        os.rename(src, tmp)
        os.rename(tmp, dst)
        return
    if os.path.lexists(dst):
        raise DestinationExists(dst)
    if os.name == "nt":
        try:
            os.rename(src, dst)  # Windows の rename は移動先があると失敗する（上書きしない）
        except FileExistsError as e:
            raise DestinationExists(dst) from e
        except OSError as e:
            if getattr(e, "winerror", None) == 17:  # ERROR_NOT_SAME_DEVICE
                _copy_then_delete(src, dst)
            else:
                raise
    else:
        try:
            os.link(src, dst)  # link は移動先があると失敗する（上書きしない）
        except FileExistsError as e:
            raise DestinationExists(dst) from e
        except OSError as e:
            if e.errno in (errno.EXDEV, errno.EPERM, errno.ENOTSUP, errno.EMLINK):
                _copy_then_delete(src, dst)
                return
            raise
        os.remove(src)
