# -*- coding: utf-8 -*-
"""换机 / 换库前的**只读**体检（不建库、不迁移、不 stamp、不写任何文件）。

对应《文档仓库/环境兼容说明.md》第七节「换机重建清单」：把整个项目拷到另一台电脑
（尤其那台也装了 PostgreSQL）时，真正要判断的是五件事——

1. 配置能不能解析（`.env` 在不在、`DB_BACKEND` 与实际生效 URI 是否一致）；
2. 目标库能不能连（PG 的服务/角色/库三件套是否齐、SQLite 文件是否可读）；
3. 迁移版本停在哪（库里的 `alembic_version` vs `migrations/versions` 的 head，
   走 `create_all` 建的 PG 库必须对上 head，否则首次启动会被 alembic 从头重放
   含 SQLite 专属 PRAGMA 的历史链而炸）；
4. 该拷的非 Git 文件在不在（`.env` / `instance/backups` / `uploads/` / `tools/`）；
5. 依赖是否齐全（psycopg2、flask_migrate、waitress 等，缺了到新机才发现就晚了）。

用法：
    python scripts/preflight_check.py           # 人类可读清单；有 FAIL 时退出码 1
    python scripts/preflight_check.py --json    # 机器可读，供交付留档 / CI

退出码：0 = 无 FAIL（允许带 WARN）；1 = 至少一条 FAIL；2 = 脚本自身异常。

**只读承诺**：全程只有 `SELECT` / `sqlite_master` 查询与文件元信息读取；SQLite 一律以
`mode=ro` 打开；不 import app（避免触发 bootstrap 建库线程）、不调用 alembic 的
upgrade/stamp、不创建目录。任何检查失败只记 FAIL，不改变任何状态。
"""
import argparse
import glob
import importlib.util
import json
import os
import re
import sqlite3
import sys
import time

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

OK, WARN, FAIL = 'OK', 'WARN', 'FAIL'
_ICON = {OK: '[OK]  ', WARN: '[WARN]', FAIL: '[FAIL]'}
_results = []          # [{level, item, detail}]
_QUIET = False         # --json 时置位：只收集不打印，避免脏 JSON


def add(level, item, detail=''):
    _results.append({'level': level, 'item': item, 'detail': detail})
    if not _QUIET:
        # 边收集边打印：体检清单要按「节 → 条目」的顺序读，攒到最后再打会串行
        print('%s %-28s %s' % (_ICON[level], item, detail))


def section(title):
    if not _QUIET:
        print('\n== %s ==' % title)


def _rel(path):
    try:
        return os.path.relpath(path, _ROOT).replace('\\', '/')
    except ValueError:
        return path


def _human_size(num):
    for unit in ('B', 'KB', 'MB', 'GB'):
        if num < 1024 or unit == 'GB':
            return '%.1f %s' % (num, unit) if unit != 'B' else '%d B' % num
        num /= 1024.0


def _mask_url(uri):
    """把口令换成 *** 再显示：体检清单会被贴进聊天/交付文档，不能带明文口令。

    走正则而不是 `make_url(...).set(password=...)`：后者会把 `***` 当成需要转义的字符，
    打出来变成 `%2A%2A%2A`，人能读不懂。
    """
    if not uri:
        return ''
    return re.sub(r'(://[^:/@]+:)[^@]*@', r'\1***@', str(uri))


_BACKEND_ALIAS = {'postgres': 'postgresql', 'postgresql': 'postgresql',
                  'sqlite': 'sqlite', 'auto': 'auto'}


# ── ① 运行环境与目录 ────────────────────────────────────────

def check_runtime():
    section('① 运行环境')
    py = sys.version_info
    ver = '%d.%d.%d' % (py[0], py[1], py[2])
    if py[:2] < (3, 10):
        add(FAIL, 'Python 版本', '%s（本仓要求 3.10 / 3.12 双兼容，务必换 3.10+）' % ver)
    else:
        add(OK, 'Python 版本', ver)
    add(OK, '项目根目录', _ROOT)
    frozen = getattr(sys, 'frozen', False)
    add(OK, '运行形态', 'PyInstaller 打包态（%s）' % getattr(sys, '_MEIPASS', '-')
        if frozen else '源码态（python 直接运行）')


def check_layout():
    section('② 该带走的文件 / 目录')
    items = [
        ('.env', '配置（含 DATABASE_URL / SECRET_KEY / AI Key），git clone 不带'),
        ('migrations/versions', '迁移链，缺了无法 stamp/upgrade'),
        ('assets/fonts/fonts.json', 'PDF 中文字体索引（入库，clone 会带）'),
        ('frontend/dist/index.html', 'SPA 构建产物；缺了页面 404（.gitignore 排除）'),
        ('uploads', '用户附件（不入库、丢了不可恢复）'),
        ('tools/mingw64', 'MinGW 编译链（OJ C/C++ 用，gitignore 整目录）'),
        ('tools/redis', '便携 Redis（可选，缺了降级 Fakeredis）'),
        ('instance/backups', '每日备份 / 迁移前快照（换机灌数据的最忠实来源）'),
        ('app.spec', 'PyInstaller 配方（入库）'),
    ]
    for rel, why in items:
        path = os.path.join(_ROOT, rel)
        exists = os.path.exists(path)
        optional = rel in ('tools/redis', 'tools/mingw64', 'frontend/dist/index.html')
        if exists:
            add(OK, rel, why)
        elif optional:
            add(WARN, rel, '缺失（可选）：%s' % why)
        else:
            add(FAIL, rel, '缺失：%s' % why)


def check_deps():
    section('③ 依赖')
    mods = [
        ('flask', 'Flask 本体', True),
        ('flask_sqlalchemy', 'ORM', True),
        ('flask_migrate', 'Alembic 接线', True),
        ('alembic', '迁移', True),
        ('sqlalchemy', 'ORM 内核', True),
        ('psycopg2', 'PG 驱动（DB_BACKEND=postgres 必需）', True),
        ('flask_bcrypt', '口令哈希', True),
        ('jwt', 'PyJWT 令牌', True),
        ('dotenv', 'python-dotenv 读 .env', True),
        ('waitress', '生产 WSGI（start-all 用）', False),
        ('redis', 'Redis 客户端', False),
        ('fakeredis', 'Redis 降级档', False),
        ('numpy', 'DS 指标', False),
        ('pandas', 'DS 指标', False),
        ('fpdf', 'PDF 导出（fpdf2）', False),
        ('docx', 'Word 导出（python-docx）', False),
        ('openpyxl', 'Excel 导入导出', False),
        ('qrcode', '邀请码二维码', False),
    ]
    for mod, label, required in mods:
        try:
            found = importlib.util.find_spec(mod) is not None
        except (ImportError, ValueError):
            found = False
        if found:
            add(OK, mod, label)
        elif required:
            add(FAIL, mod, '缺少（%s）→ pip install -r requirements.txt' % label)
        else:
            add(WARN, mod, '缺少（%s）→ 对应功能会降级/不可用' % label)


# ── ④ 配置解析 ──────────────────────────────────────────────

def load_config():
    """返回 (Config 类, 错误)。import config 会在类体里解析并探活 PG——
    它抛异常本身就是最重的体检结论（postgres 档连不上即拒起），所以只捕获不吞掉。"""
    try:
        import config as m
        return m.Config, None
    except Exception as exc:               # noqa: BLE001
        return None, exc


def read_env_file():
    path = os.path.join(_ROOT, '.env')
    if not os.path.exists(path):
        return {}
    try:
        from dotenv import dotenv_values
        return dict(dotenv_values(path) or {})
    except Exception:
        out = {}
        with open(path, 'r', encoding='utf-8', errors='replace') as fh:
            for line in fh:
                line = line.strip()
                if line and not line.startswith('#') and '=' in line:
                    k, v = line.split('=', 1)
                    out[k.strip()] = v.strip()
        return out


def check_config(cfg, cfg_err, env):
    section('④ 配置解析')
    if cfg is None:
        add(FAIL, 'import config', '配置解析失败（多半是 DB_BACKEND=postgres 但连不上）：%s'
            % str(cfg_err).splitlines()[0][:300])
        backend = env.get('DB_BACKEND', 'auto')
        add(WARN, 'DB_BACKEND（来自 .env 原始值）', backend)
        add(WARN, 'DATABASE_URL（来自 .env 原始值）', _mask_url(env.get('DATABASE_URL', '')))
        return {'backend': backend, 'uri': env.get('DATABASE_URL', ''),
                'active': 'unknown', 'mirror_enabled': False, 'mirror_db': None,
                'offline': False}
    backend = getattr(cfg, 'DB_BACKEND', '?')
    uri = getattr(cfg, 'SQLALCHEMY_DATABASE_URI', '')
    active = getattr(cfg, 'DB_ACTIVE_BACKEND', '?')
    add(OK, 'DB_BACKEND', '%s（生效后端 %s）' % (backend, active))
    add(OK, 'DATABASE_URL', _mask_url(uri))
    if _BACKEND_ALIAS.get(backend, backend) != _BACKEND_ALIAS.get(active, active) and backend != 'auto':
        add(FAIL, '后端一致性', 'DB_BACKEND=%s 但生效后端 %s' % (backend, active))
    if active == 'postgresql':
        add(OK, '库模式', 'PG 主库 + SQLite 实时镜像（镜像可按需关）')
    elif getattr(cfg, 'DB_OFFLINE_MODE', False):
        add(WARN, '库模式', '离线交付模式：%s（本地 SQLite 可写，回主库后需 offline_merge 归并）'
            % (getattr(cfg, 'DB_OFFLINE_REASON', '') or '-'))
    else:
        add(WARN, '库模式', 'SQLite 单库（无 PG 主库）')
    if not env.get('SECRET_KEY'):
        add(FAIL, 'SECRET_KEY', '未配置（JWT 签发/CSRF 会失效）')
    else:
        add(OK, 'SECRET_KEY', '已配置（长度 %d，不显示内容）' % len(env.get('SECRET_KEY') or ''))
    if not env.get('DOUBAN_API_KEY'):
        add(WARN, 'DOUBAN_API_KEY', '未配置 → AI 出题/批改/答疑全部降级（换机常忘带）')
    else:
        add(OK, 'DOUBAN_API_KEY', '已配置（不显示内容）')
    dump_path = (env.get('PG_DUMP_PATH') or '').strip('"')
    if dump_path:
        if os.path.exists(dump_path):
            add(OK, 'PG_DUMP_PATH', dump_path)
        else:
            add(WARN, 'PG_DUMP_PATH', '指向的 exe 不存在：%s（新机装 PG 版本不同要改）' % dump_path)
    return {'backend': backend, 'uri': uri, 'active': active,
            'mirror_enabled': bool(getattr(cfg, 'SQLITE_MIRROR_ENABLED', False)),
            'mirror_db': getattr(cfg, 'SQLITE_MIRROR_DB', None),
            'offline': bool(getattr(cfg, 'DB_OFFLINE_MODE', False))}


# ── ⑤ 迁移版本 ──────────────────────────────────────────────

def migration_head():
    """算本地迁移链的 head（不连库）。优先用 alembic 的 ScriptDirectory，
    它读不懂（依赖缺失等）时退回正则：revision / down_revision 解析。"""
    versions = os.path.join(_ROOT, 'migrations', 'versions')
    files = sorted(glob.glob(os.path.join(versions, '*.py')))
    info = {'dir': versions, 'files': len(files), 'heads': [], 'total': 0, 'script': None}
    try:
        from alembic.config import Config as AlembicConfig
        from alembic.script import ScriptDirectory
        acfg = AlembicConfig()
        acfg.set_main_option('script_location', os.path.join(_ROOT, 'migrations'))
        script = ScriptDirectory.from_config(acfg)
        info['script'] = script
        info['heads'] = list(script.get_heads())
        info['total'] = len(list(script.walk_revisions()))
        return info
    except Exception:                       # noqa: BLE001
        pass
    revs, downs = {}, set()
    for path in files:
        try:
            with open(path, 'r', encoding='utf-8', errors='replace') as fh:
                text = fh.read()
        except OSError:
            continue
        m_rev = re.search(r"^revision\s*=\s*['\"]([^'\"]+)['\"]", text, re.M)
        if not m_rev:
            continue
        rev = m_rev.group(1)
        revs[rev] = path
        m_down = re.search(r"^down_revision\s*=\s*(.+)$", text, re.M)
        if m_down:
            for name in re.findall(r"['\"]([^'\"]+)['\"]", m_down.group(1)):
                downs.add(name)
    info['heads'] = sorted(set(revs) - downs)
    info['total'] = len(revs)
    return info


def check_migration(info):
    section('⑤ 迁移链（本地文件）')
    if not info['files']:
        add(FAIL, 'migrations/versions', '目录为空或不存在：%s' % _rel(info['dir']))
        return
    add(OK, 'revision 文件', '%d 个（链上 %d 版）' % (info['files'], info['total']))
    if len(info['heads']) == 1:
        add(OK, 'head', info['heads'][0])
    elif not info['heads']:
        add(FAIL, 'head', '算不出 head（revision/down_revision 断链）')
    else:
        add(FAIL, 'head', '存在多个 head，分支未合并：%s' % ', '.join(info['heads']))


# ── ⑥ 目标库连通性与版本 ────────────────────────────────────

def _open_sqlite_ro(path):
    uri = 'file:%s?mode=ro' % path.replace('\\', '/')
    return sqlite3.connect(uri, uri=True, timeout=5)


def check_sqlite_db(path, label):
    section('⑥ %s（只读打开）' % label)
    if not path or not os.path.exists(path):
        add(FAIL, _rel(path or '(未配置)'), '文件不存在')
        return None
    size = os.path.getsize(path)
    age = (time.time() - os.path.getmtime(path)) / 3600.0
    add(OK, _rel(path), '%s，最后写入 %.1f 小时前' % (_human_size(size), age))
    for side in ('-wal', '-shm'):
        if os.path.exists(path + side):
            add(WARN, _rel(path) + side,
                '存在侧车文件：该库仍是 WAL 模式，**只拷 .db 会丢最近写入**，先 --resync 或连侧车一起拷')
    try:
        conn = _open_sqlite_ro(path)
    except sqlite3.Error as exc:
        add(FAIL, 'SQLite 打开', str(exc))
        return None
    try:
        cur = conn.cursor()
        tables = [row[0] for row in cur.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        add(OK if len(tables) >= 20 else FAIL, '表数量',
            '%d 张%s' % (len(tables), '' if len(tables) >= 20 else '（<20，镜像/库不达标会被拒起）'))
        if 'alembic_version' in tables:
            row = cur.execute('SELECT version_num FROM alembic_version').fetchone()
            add(OK if row and row[0] else FAIL, 'alembic_version', (row[0] if row else '空表（未 stamp）'))
            version = row[0] if row else None
        else:
            add(FAIL, 'alembic_version', '缺表（未 stamp / 不是本项目的库）')
            version = None
        if 'user' in tables:
            n = cur.execute('SELECT COUNT(*) FROM "user"').fetchone()[0]
            add(OK if n > 0 else WARN, 'user 表', '%d 行%s' % (n, '' if n else '（空库，镜像探活会判不达标）'))
        else:
            add(FAIL, 'user 表', '不存在（不是本项目的库）')
        return version
    except sqlite3.Error as exc:
        add(FAIL, 'SQLite 查询', str(exc))
        return None
    finally:
        conn.close()


def check_pg(cfg):
    section('⑥ PostgreSQL（只读连接）')
    from sqlalchemy import create_engine, text
    uri = getattr(cfg, 'SQLALCHEMY_DATABASE_URI', '')
    opts = dict(getattr(cfg, 'SQLALCHEMY_ENGINE_OPTIONS', {}) or {})
    try:
        engine = create_engine(uri, **opts)
    except Exception as exc:                # noqa: BLE001
        add(FAIL, '建引擎', str(exc).splitlines()[0][:300])
        return
    try:
        with engine.connect() as conn:
            add(OK, '连接', _mask_url(uri))
            try:
                sv = conn.execute(text('SHOW server_version')).scalar()
                add(OK, '服务端版本', str(sv))
            except Exception as exc:        # noqa: BLE001
                add(WARN, '服务端版本', str(exc).splitlines()[0][:160])
            tables = conn.execute(text(
                "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = 'public'"
            )).scalar()
            add(OK if tables and tables >= 20 else FAIL, 'public 表数量',
                '%s 张%s' % (tables, '' if tables and tables >= 20 else '（<20，多半是空库/没灌数据）'))
            version = None
            try:
                row = conn.execute(text('SELECT version_num FROM alembic_version')).fetchone()
                version = row[0] if row else None
                add(OK if version else FAIL, 'alembic_version',
                    version or '空表（未 stamp，首次启动会重放历史链）')
            except Exception:               # noqa: BLE001
                add(FAIL, 'alembic_version', '表不存在（未 stamp；走 create_all 建库必须 stamp）')
            try:
                n = conn.execute(text('SELECT COUNT(*) FROM "user"')).scalar()
                add(OK if n and n > 0 else WARN, 'user 表', '%s 行%s'
                    % (n, '' if n else '（空库：尚未灌数据，或刚 create_all）'))
            except Exception as exc:        # noqa: BLE001
                add(FAIL, 'user 表', '查询失败：%s' % str(exc).splitlines()[0][:160])
            return version
    except Exception as exc:                # noqa: BLE001
        add(FAIL, '连接', '%s\n        → 查角色/库是否已建、口令是否与 .env 逐字一致、端口是否 5432'
            % str(exc).splitlines()[0][:300])
        return None
    finally:
        engine.dispose()


def check_version_alignment(db_version, info):
    section('⑦ 版本对齐（库 vs 代码）')
    heads = info.get('heads') or []
    if not heads:
        add(WARN, '版本对齐', '本地算不出 head，跳过比对')
        return
    head = heads[0]
    if not db_version:
        add(FAIL, '版本对齐', '库未 stamp；走 create_all 建的 PG 库必须 `flask db stamp %s`' % head)
        return
    if db_version == head:
        add(OK, '版本对齐', '库与代码同为 %s' % head)
        return
    script = info.get('script')
    behind = None
    if script is not None:
        try:
            chain = [r.revision for r in script.walk_revisions(base='base', head=head)]
            behind = db_version in chain
        except Exception:                   # noqa: BLE001
            behind = None
    if behind is True:
        add(WARN, '版本对齐', '库停在 %s，代码 head 是 %s → 需 `flask db upgrade`'
            '（PG 历史链含 SQLite 专属语句，老库升级前先备份）' % (db_version, head))
    elif behind is False:
        add(FAIL, '版本对齐', '库版本 %s 不在代码链上（库比代码新，或来自别的分支）' % db_version)
    else:
        add(WARN, '版本对齐', '库=%s / 代码 head=%s（无法判定先后，请人工确认）' % (db_version, head))


# ── ⑧ 镜像与备份 ────────────────────────────────────────────

def check_mirror(cfg_info):
    path = cfg_info.get('mirror_db') or os.path.join(_ROOT, 'instance', 'exam_system.db')
    if cfg_info.get('active') != 'postgresql':
        return                          # SQLite 单库时它就是主库，已在 ⑥ 检查
    section('⑧ PG → SQLite 镜像')
    if not cfg_info.get('mirror_enabled'):
        add(WARN, 'SQLITE_MIRROR_ENABLED', '已关闭（/healthz 不报镜像；换机时无单文件副本可拷）')
        return
    if not os.path.exists(path):
        add(WARN, _rel(path), '镜像尚不存在（首次启动会自动 bootstrap 建）')
        return
    age = (time.time() - os.path.getmtime(path)) / 3600.0
    add(OK if age <= 24 else WARN, _rel(path),
        '%s，最后写入 %.1f 小时前%s' % (_human_size(os.path.getsize(path)), age,
                                '' if age <= 24 else '（>24h，可能已漂移，建议 --reconcile）'))
    add(OK, '对账入口', 'python scripts/mirror_pg_to_sqlite.py --reconcile / --fix')


def check_backups():
    section('⑨ 备份')
    bdir = os.path.join(_ROOT, 'instance', 'backups')
    if not os.path.isdir(bdir):
        add(WARN, _rel(bdir), '目录不存在（换机灌数据将失去最忠实来源）')
        return
    dumps = sorted(glob.glob(os.path.join(bdir, '*.dump')) + glob.glob(os.path.join(bdir, '*.db')),
                   key=os.path.getmtime, reverse=True)
    if not dumps:
        add(WARN, _rel(bdir), '没有任何 *.dump / *.db 备份')
        return
    newest = dumps[0]
    add(OK, '备份文件', '%d 份，最新：%s（%s）' % (len(dumps), _rel(newest), _human_size(os.path.getsize(newest))))
    if newest.endswith('.dump'):
        add(OK, '换机灌数据（推荐）', "pg_restore -U exam -d exam_system --no-owner --exit-on-error '<%s>'" % _rel(newest))
    else:
        add(WARN, '换机灌数据', '最新备份是 .db：需先对齐 SQLite 到 head 再跑 '
                                'scripts/migrate_sqlite_to_postgres.py')


# ── 主流程 ──────────────────────────────────────────────────

def main():
    global _QUIET
    ap = argparse.ArgumentParser(description='换机/换库前的只读体检')
    ap.add_argument('--json', action='store_true', help='输出 JSON（交付留档 / CI）')
    args = ap.parse_args()
    _QUIET = bool(args.json)

    if not args.json:
        print('=' * 74)
        print(' 换机/换库前只读体检 —— 不建库、不迁移、不写文件')
        print(' 清单依据：《文档仓库/环境兼容说明.md》第七节')
        print('=' * 74)

    check_runtime()
    check_layout()
    check_deps()
    env = read_env_file()
    cfg, cfg_err = load_config()
    cfg_info = check_config(cfg, cfg_err, env)
    minfo = migration_head()
    check_migration(minfo)

    db_version = None
    if cfg is not None and cfg_info.get('active') == 'postgresql':
        db_version = check_pg(cfg)
    else:
        mirror_db = cfg_info.get('mirror_db') or os.path.join(_ROOT, 'instance', 'exam_system.db')
        db_version = check_sqlite_db(mirror_db, 'SQLite 主库 / 镜像')
    check_version_alignment(db_version, minfo)
    check_mirror(cfg_info)
    check_backups()

    fails = [r for r in _results if r['level'] == FAIL]
    warns = [r for r in _results if r['level'] == WARN]
    if args.json:
        print(json.dumps({'root': _ROOT, 'checked_at': time.strftime('%Y-%m-%d %H:%M:%S'),
                          'summary': {'ok': len(_results) - len(fails) - len(warns),
                                      'warn': len(warns), 'fail': len(fails)},
                          'results': _results}, ensure_ascii=False, indent=2))
    else:
        print('\n' + '-' * 74)
        print(' 合计 %d 项：OK %d / WARN %d / FAIL %d'
              % (len(_results), len(_results) - len(fails) - len(warns), len(warns), len(fails)))
        if fails:
            print(' 先修 FAIL 再换机；WARN 多为可选件缺失或版本落后，按需处理。')
        else:
            print(' 未发现阻断项，可以按《环境兼容说明.md》第七节继续。')
        print('-' * 74)
    return 1 if fails else 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception as exc:                # noqa: BLE001
        import traceback
        traceback.print_exc()
        print('脚本自身异常：%s' % exc, file=sys.stderr)
        sys.exit(2)
