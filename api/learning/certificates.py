"""自我学习模块 拆分产物（v8.0 Phase A）：子域 certificates。

整段搬移自 api/learning_routes.py L5222-L5790（12 个端点），逻辑/URL/装饰器零改动；
共享 import 与跨子域 helper 经 _shared 的 __all__ 一次取全。
"""
from api.learning._shared import *  # noqa: F401,F403


@api_learning_bp.route('/learning/certificates/mine', methods=['GET'])
def api_certificates_mine():
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    certs = PathCertificate.query.filter_by(user_id=user.id) \
        .order_by(PathCertificate.earned_at.desc()).all()
    return jsonify([_certificate_to_dict(c, brief=True) for c in certs])

@api_learning_bp.route('/learning/certificates/<int:cert_id>', methods=['GET'])
def api_certificate_detail(cert_id):
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    cert = db.session.get(PathCertificate, cert_id)
    if not cert or cert.user_id != user.id:
        return jsonify({'message': '证书不存在'}), 404
    return jsonify(_certificate_to_dict(cert, brief=False))

def _certificate_to_dict(c, brief=False):
    d = {
        'id': c.id, 'serial_no': c.serial_no,
        'path_id': c.path_id, 'path_title': (c.summary or {}).get('path_title') if c.summary else None,
        'final_score': c.final_score,
        'earned_at': iso_local(c.earned_at),
    }
    if not brief:
        d['summary'] = c.summary or {}
        d['username'] = c.user.username if c.user else None
    return d

# ════════════════════════════════════════════════════════════
#  v6.4 证书中心：多源聚合（系统结业 + 跨模块赛季 + 社会第三方）
# ════════════════════════════════════════════════════════════

_SEASON_GRADE_LABELS = {'gold': '金奖', 'silver': '银奖', 'bronze': '铜奖', 'merit': '纪念奖'}

def _get_competition_cert_model():
    """防御性导入赛季证书模型（独立模块，缺失时证书墙降级为不含跨模块证书）。"""
    try:
        from competition.models import CompetitionCertificate
        return CompetitionCertificate
    except Exception:
        logger.exception('赛季证书模型导入失败，证书墙降级为不含跨模块证书')
        return None

def _wall_item_system(c):
    s = c.summary or {}
    return {
        'kind': 'system', 'id': c.id, 'uid': f'system-{c.id}', 'group': 'system',
        'category': 'system', 'category_label': '系统结业',
        'title': s.get('path_title') or '学习路径结业证书',
        'subtitle': f"终测 {(c.final_score or 0) * 100:.0f} 分",
        'serial_no': c.serial_no, 'earned_at': iso_local(c.earned_at),
        'verify_status': 'verified', 'verify_label': '已核验',
        'extra': {'final_score': c.final_score, 'major_name': s.get('major_name')},
    }

def _wall_item_module(c):
    s = c.summary or {}
    grade_label = s.get('grade_label') or _SEASON_GRADE_LABELS.get(c.grade, c.grade)
    sub = f'段位 {c.tier} · 第 {c.rank} 名' if c.rank else (c.tier or '')
    return {
        'kind': 'module', 'id': c.id, 'uid': f'module-{c.id}', 'group': 'module',
        'category': 'module', 'category_label': '跨模块',
        'title': f'{c.season} 赛季 · {grade_label}',
        'subtitle': sub,
        'serial_no': c.serial_no, 'earned_at': iso_local(c.earned_at),
        'verify_status': 'verified', 'verify_label': '已核验',
        'extra': {'grade': c.grade, 'grade_label': grade_label, 'tier': c.tier,
                  'rank': c.rank, 'points': c.points, 'total_players': c.total_players},
    }

def _wall_item_social(c, with_owner=False):
    d = {
        'kind': 'social', 'id': c.id, 'uid': f'social-{c.id}', 'group': 'social',
        'category': c.category, 'category_label': CERT_CATEGORY_LABELS.get(c.category, c.category),
        'title': c.title,
        'subtitle': ' · '.join(x for x in [c.issuer, c.grade] if x),
        'serial_no': c.serial_no, 'earned_at': iso_local(c.earned_date or c.created_at),
        'verify_status': c.verify_status,
        'verify_label': CERT_VERIFY_LABELS.get(c.verify_status, c.verify_status),
        'has_file': bool(c.file_name),
        'extra': {'cert_no': c.cert_no, 'verify_note': c.verify_note},
    }
    if with_owner and c.owner is not None:
        d['owner'] = {'id': c.user_id, 'username': c.owner.username}
    return d

def _social_detail(c):
    d = _wall_item_social(c, with_owner=True)
    d.update({
        'issuer': c.issuer, 'cert_no': c.cert_no, 'grade': c.grade, 'note': c.note,
        'verify_note': c.verify_note,
        'earned_date': iso_local(c.earned_date) if c.earned_date else None,
        'created_at': iso_local(c.created_at),
        'verified_at': iso_local(c.verified_at) if c.verified_at else None,
        'file': {'orig': c.file_orig, 'size': c.file_size,
                 'url': f'/api/learning/certificates/social/{c.id}/file'} if c.file_name else None,
        'username': c.owner.username if c.owner else None,
    })
    return d

@api_learning_bp.route('/learning/certificates/wall', methods=['GET'])
def api_certificates_wall():
    """证书墙：聚合系统结业/跨模块赛季/社会第三方三类，按获证时间倒序；返回各分类计数。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    items = []

    sys_certs = PathCertificate.query.filter_by(user_id=user.id) \
        .order_by(PathCertificate.earned_at.desc()).all()
    items += [_wall_item_system(c) for c in sys_certs]

    CC = _get_competition_cert_model()
    mod_certs = []
    if CC is not None:
        mod_certs = CC.query.filter_by(user_id=user.id).order_by(CC.earned_at.desc()).all()
        items += [_wall_item_module(c) for c in mod_certs]

    soc_certs = UserCertificate.query.filter_by(user_id=user.id) \
        .order_by(UserCertificate.created_at.desc()).all()
    items += [_wall_item_social(c) for c in soc_certs]

    # v7.19 展示态：公开开关/浏览数/已分享的社区帖都在旁表里，一次取回按 (kind, id) 并进
    # 各行（逐行查会打成 N+1）；没有展示行的证书就是私有，缺省口径不写库也能正确展示
    displays = _display_map(user.id)
    for it in items:
        _apply_display(it, displays.get((it['kind'], it['id'])))

    items.sort(key=lambda x: x.get('earned_at') or '', reverse=True)
    pending = sum(1 for c in soc_certs if c.verify_status == 'pending')
    tabs = {'all': len(items), 'system': len(sys_certs),
            'module': len(mod_certs), 'social': len(soc_certs)}
    return jsonify({'items': items, 'tabs': tabs, 'pending_mine': pending,
                    'is_teacher': user.role == 'teacher',
                    'category_labels': CERT_CATEGORY_LABELS,
                    'kind_labels': CERT_KIND_LABELS})

@api_learning_bp.route('/learning/certificates/<kind>/<int:cid>', methods=['GET'])
def api_certificate_unified(kind, cid):
    """统一证书详情：按 kind 分发（system/module/social）。

    v7.19 加了对外可见的一层：本人开了「公开」的证书，他人也能读，但走脱敏视图且
    计一次浏览；本人/教师仍看原来的完整视图（证书编号、核验意见、佐证附件都在）。
    """
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    if kind in CERT_KIND_LABELS:
        cert = _cert_obj(kind, cid)
        if cert is None:
            return jsonify({'message': '证书不存在'}), 404
        if cert.user_id != user.id and user.role != 'teacher':
            d = CertificateDisplay.query.filter_by(cert_kind=kind, cert_id=cid).first()
            if d is None or not d.is_public:
                # 未公开的证书对外与「不存在」同口径：不透露它存在过，免得公开开关变成探测点
                return jsonify({'message': '证书不存在'}), 404
            d.views = (d.views or 0) + 1
            db.session.commit()
            return jsonify(_certificate_public(kind, cert, d))
        # 本人/教师看完整视图：展示态也得跟着回来，否则前端的公开开关一刷新就弹回关
        mine = _display_map(cert.user_id).get((kind, cid))
    if kind == 'system':
        cert = db.session.get(PathCertificate, cid)
        if not cert or cert.user_id != user.id:
            return jsonify({'message': '证书不存在'}), 404
        data = _certificate_to_dict(cert, brief=False)
        data['kind'] = 'system'
        data['is_mine'] = cert.user_id == user.id
        return jsonify(_apply_display(data, mine))
    if kind == 'module':
        CC = _get_competition_cert_model()
        if CC is None:
            return jsonify({'message': '证书不存在'}), 404
        cert = db.session.get(CC, cid)
        if not cert or cert.user_id != user.id:
            return jsonify({'message': '证书不存在'}), 404
        s = cert.summary or {}
        grade_label = s.get('grade_label') or _SEASON_GRADE_LABELS.get(cert.grade, cert.grade)
        data = {
            'kind': 'module', 'id': cert.id, 'serial_no': cert.serial_no,
            'season': cert.season, 'grade': cert.grade, 'grade_label': grade_label,
            'tier': cert.tier, 'rank': cert.rank, 'points': cert.points,
            'total_players': cert.total_players, 'earned_at': iso_local(cert.earned_at),
            'username': cert.author.username if cert.author else None, 'summary': s,
            'is_mine': cert.user_id == user.id,
        }
        return jsonify(_apply_display(data, mine))
    if kind == 'social':
        cert = db.session.get(UserCertificate, cid)
        if not cert or (cert.user_id != user.id and user.role != 'teacher'):
            return jsonify({'message': '证书不存在'}), 404
        data = _social_detail(cert)
        data['is_mine'] = cert.user_id == user.id
        return jsonify(_apply_display(data, mine))
    return jsonify({'message': '未知证书类型'}), 400

@api_learning_bp.route('/learning/certificates/social', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_certificate_social_create():
    """登记社会/第三方证书：表单字段 + 可选佐证附件（multipart），提交后为待核验。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    title = (request.form.get('title') or '').strip()
    if not title:
        return jsonify({'message': '请填写证书名称'}), 400
    category = (request.form.get('category') or 'other').strip()
    if category not in CERT_CATEGORY_LABELS:
        category = 'other'
    cert = UserCertificate(
        user_id=user.id, category=category, title=title[:200],
        issuer=(request.form.get('issuer') or '').strip()[:120] or None,
        cert_no=(request.form.get('cert_no') or '').strip()[:80] or None,
        grade=(request.form.get('grade') or '').strip()[:60] or None,
        note=(request.form.get('note') or '').strip()[:2000] or None,
        serial_no=eng.gen_serial_no(), verify_status='pending',
    )
    try:
        cert.earned_date = parse_dt((request.form.get('earned_date') or '').strip())
    except (ValueError, TypeError):
        cert.earned_date = None
    file = request.files.get('file')
    if file and file.filename:
        try:
            stored, size = save_upload(file, 'cert', _UPLOAD_DIR)
        except ValueError as e:
            return jsonify({'message': str(e)}), 400
        cert.file_name, cert.file_orig, cert.file_size = stored, file.filename[:200], size
    db.session.add(cert)
    db.session.commit()
    return jsonify({'message': '已提交，等待教师核验', 'certificate': _social_detail(cert)}), 201

@api_learning_bp.route('/learning/certificates/social/<int:cid>', methods=['DELETE'])
def api_certificate_social_delete(cid):
    """删除社会证书：本人可删自己的；教师可删任意（驳回后清理）。附件一并清理。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    cert = db.session.get(UserCertificate, cid)
    if not cert:
        return jsonify({'message': '证书不存在'}), 404
    if cert.user_id != user.id and user.role != 'teacher':
        return jsonify({'message': '无权删除'}), 403
    if cert.file_name:
        try:
            os.remove(os.path.join(_UPLOAD_DIR, cert.file_name))
        except OSError:
            pass
    # 展示态旁表跟着清：不留「证书没了、广场里还挂着一行公开记录」的孤儿
    # 逐行 db.session.delete 而非 query.delete()：bulk 写不进 PG→SQLite 实时镜像（v7.5 实锤坑）
    for d in CertificateDisplay.query.filter_by(cert_kind='social', cert_id=cid).all():
        db.session.delete(d)
    db.session.delete(cert)
    db.session.commit()
    return jsonify({'message': '已删除'})

@api_learning_bp.route('/learning/certificates/social/pending', methods=['GET'])
def api_certificate_social_pending():
    """教师：全站待核验社会证书列表。"""
    user, err = require_teacher()
    if err:
        return err
    certs = UserCertificate.query.filter_by(verify_status='pending') \
        .order_by(UserCertificate.created_at.asc()).all()
    return jsonify({'items': [_social_detail(c) for c in certs]})

@api_learning_bp.route('/learning/certificates/social/<int:cid>/verify', methods=['POST'])
def api_certificate_social_verify(cid):
    """教师核验：action=verify|reject，附意见；结果通知提交人。"""
    user, err = require_teacher()
    if err:
        return err
    cert = db.session.get(UserCertificate, cid)
    if not cert:
        return jsonify({'message': '证书不存在'}), 404
    data = request.get_json(silent=True) or {}
    action = (data.get('action') or '').strip()
    if action not in ('verify', 'reject'):
        return jsonify({'message': 'action 需为 verify 或 reject'}), 400
    cert.verify_status = 'verified' if action == 'verify' else 'rejected'
    cert.verify_note = (data.get('note') or '').strip()[:200] or None
    cert.verified_by = user.id
    cert.verified_at = utcnow()
    db.session.commit()
    result = '已通过核验' if cert.verify_status == 'verified' else '未通过核验'
    create_notification(
        cert.user_id, '证书核验结果',
        f'你提交的「{cert.title}」{result}。' + (f'教师意见：{cert.verify_note}' if cert.verify_note else ''),
        type='success' if cert.verify_status == 'verified' else 'warning',
        related_type='certificate', related_id=cert.id,
    )
    return jsonify({'message': f'已{result}', 'certificate': _social_detail(cert)})

@api_learning_bp.route('/learning/certificates/social/<int:cid>/file', methods=['GET'])
def api_certificate_social_file(cid):
    """下载社会证书佐证附件：本人或教师可取。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    cert = db.session.get(UserCertificate, cid)
    if not cert or not cert.file_name:
        return jsonify({'message': '附件不存在'}), 404
    if cert.user_id != user.id and user.role != 'teacher':
        return jsonify({'message': '无权下载该附件'}), 403
    return send_from_directory(_UPLOAD_DIR, cert.file_name,
                               as_attachment=True, download_name=cert.file_orig)

# ══ v7.19 证书公开与分享：展示态旁表 / 证书广场 / 一键发到社区中心 ══

def _cert_model_of(kind):
    """kind -> 证书模型；赛季证书走防御性导入，拿不到就是 None（该 kind 整体降级）。"""
    if kind == 'system':
        return PathCertificate
    if kind == 'module':
        return _get_competition_cert_model()
    if kind == 'social':
        return UserCertificate
    return None

def _cert_obj(kind, cid):
    """三源证书统一取实体，取不到返回 None（调用方一律当「不存在」处理）。"""
    model = _cert_model_of(kind)
    return db.session.get(model, cid) if model is not None else None

def _display_map(user_id):
    """一次取回本人全部展示态，按 (cert_kind, cert_id) 建索引供证书墙并入。"""
    return {(d.cert_kind, d.cert_id): d for d in
            db.session.query(CertificateDisplay).filter_by(user_id=user_id).all()}

def _ensure_display(user_id, kind, cid):
    """get-or-create 展示态行（只 flush 不 commit，由调用方统一提交）。

    并发双插靠 (cert_kind, cert_id) 唯一约束兜住：撞了就取已存在的那行，不把
    「同时点了两次公开」变成 500。"""
    d = CertificateDisplay.query.filter_by(cert_kind=kind, cert_id=cid).first()
    if d is None:
        d = CertificateDisplay(user_id=user_id, cert_kind=kind, cert_id=cid,
                               is_public=False, views=0)
        db.session.add(d)
        try:
            db.session.flush()
        except IntegrityError:
            db.session.rollback()
            d = CertificateDisplay.query.filter_by(cert_kind=kind, cert_id=cid).first()
    return d

def _apply_display(item, d):
    """把展示态并进展示字典；d 为 None（从没设置过）时按私有零浏览零分享。"""
    item['is_public'] = bool(d.is_public) if d is not None else False
    item['views'] = int(d.views or 0) if d is not None else 0
    item['share_post_id'] = d.share_post_id if d is not None else None
    return item

def _public_cert_item(kind, cert):
    """对外视图：复用各自序列化后剪掉个人材料。

    证书编号（现实证件号）、教师核验意见、佐证附件都属于证书本体之外的东西，
    公开一张证书不等于公开这些；系统编号留着，那正是站内可核验的意义。"""
    if kind == 'system':
        item = _wall_item_system(cert)
    elif kind == 'module':
        item = _wall_item_module(cert)
    elif kind == 'social':
        item = _wall_item_social(cert)
        item['extra'] = {}
        item.pop('has_file', None)
    else:
        return None
    item['cert_kind_label'] = CERT_KIND_LABELS.get(kind, kind)
    return item

def _certificate_public(kind, cert, display):
    """他人读公开证书的完整响应：脱敏正文 + 属主名字 + 展示态。"""
    data = _public_cert_item(kind, cert)
    if kind == 'social':
        data['issuer'] = cert.issuer
        data['grade'] = cert.grade
        data['earned_date'] = iso_local(cert.earned_date) if cert.earned_date else None
    owner = db.session.get(User, cert.user_id)
    data['owner'] = {'id': cert.user_id, 'username': owner.username if owner else None}
    return _apply_display(data, display)

@api_learning_bp.route('/learning/certificates/<kind>/<int:cid>/display', methods=['PUT'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_certificate_display(kind, cid):
    """公开 / 取消公开一份证书（仅本人）。

    登记即可公开：教师核验状态只作为角标跟着展示，不当公开门禁——现实里大量证书
    （校内奖/公司证/旧证）根本不会来走这套核验，卡住只会把功能堵死。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    if kind not in CERT_KIND_LABELS:
        return jsonify({'message': '未知证书类型：' + kind, 'kinds': sorted(CERT_KIND_LABELS)}), 400
    cert = _cert_obj(kind, cid)
    if not cert or cert.user_id != user.id:
        return jsonify({'message': '证书不存在'}), 404
    data = request.get_json(silent=True) or {}
    if 'is_public' not in data:
        return jsonify({'message': '请提供 is_public'}), 400
    on = bool(data.get('is_public'))
    d = _ensure_display(user.id, kind, cid)
    d.is_public = on
    db.session.commit()
    return jsonify({'message': '已公开到证书广场' if on else '已从证书广场撤下',
                    'is_public': on, 'views': int(d.views or 0),
                    'share_post_id': d.share_post_id})

@api_learning_bp.route('/learning/certificates/square', methods=['GET'])
@limiter.limit('60/minute')
def api_certificate_square():
    """证书广场：全站公开证书的卡片墙，可按类型/类别/关键词筛，按最新/最热排。

    展示态与证书本体分家后，这里必须自己拼「取公开行 -> 回源取证书 -> 脱敏」这一段；
    候选集每类上限 500 份（荣誉类内容量级远小于此），换来的是三类证书共用一套
    公开/浏览/分享语义，且系统颁发的证书行始终不被写。

    owner=<uid> 用于他人主页拉「他公开的证书」：仍只给脱敏视图，不因为走了主页就多出什么。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    kind = (request.args.get('kind') or '').strip()
    category = (request.args.get('category') or '').strip()
    q = (request.args.get('q') or '').strip()
    sort = request.args.get('sort') or 'latest'
    try:
        owner = int(request.args.get('owner') or 0) or None
    except (TypeError, ValueError):
        owner = None
    try:
        page = max(1, int(request.args.get('page', 1)))
        size = min(60, max(1, int(request.args.get('size', 24))))
    except (TypeError, ValueError):
        page, size = 1, 24

    kinds = [kind] if kind in CERT_KIND_LABELS else list(CERT_KIND_LABELS)
    items = []
    for k in kinds:
        model = _cert_model_of(k)
        if model is None:
            continue
        displays = (db.session.query(CertificateDisplay)
                    .filter(CertificateDisplay.cert_kind == k,
                            CertificateDisplay.is_public.is_(True))
                    .limit(500).all())
        if not displays:
            continue
        shown = {d.cert_id: d for d in displays}
        certs = model.query.filter(model.id.in_(list(shown))).all()
        for c in certs:
            d = shown.get(c.id)
            # 展示行记的属主与证书对不上就是脏数据（证书被删后重建撞了 id 之类），不参与公开
            if d is None or d.user_id != c.user_id:
                continue
            item = _public_cert_item(k, c)
            if item is None:
                continue
            if category and item.get('category') != category:
                continue
            if q and q.lower() not in ((item.get('title') or '') + (item.get('subtitle') or '')).lower():
                continue
            _apply_display(item, d)
            item['owner'] = {'id': d.user_id, 'username': d.user.username if d.user else None}
            if owner and item['owner']['id'] != owner:
                continue
            items.append(item)

    if sort == 'hot':
        items.sort(key=lambda x: (-x['views'], x.get('earned_at') or ''))
    else:
        items.sort(key=lambda x: x.get('earned_at') or '', reverse=True)
    total = len(items)
    start = (page - 1) * size
    return jsonify({'items': items[start:start + size], 'total': total, 'page': page,
                    'size': size, 'kind_labels': CERT_KIND_LABELS,
                    'category_labels': CERT_CATEGORY_LABELS})

@api_learning_bp.route('/learning/certificates/<kind>/<int:cid>/share', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_certificate_share(kind, cid):
    """把一份证书发成社区经验帖，并顺带公开到证书广场。

    分享即公开：帖子里已经写着证书名称与获证时间，本体还留在私有就是「帖能看、
    证不能看」的割裂。已分享过且原帖还在时直接回原帖 id，避免连点两次在社区里
    刷出两串一模一样的荣誉帖。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    if kind not in CERT_KIND_LABELS:
        return jsonify({'message': '未知证书类型：' + kind}), 400
    cert = _cert_obj(kind, cid)
    if not cert or cert.user_id != user.id:
        return jsonify({'message': '证书不存在'}), 404

    display = _ensure_display(user.id, kind, cid)
    if display.share_post_id:
        from database.models import CommunityPost
        alive = db.session.get(CommunityPost, display.share_post_id)
        if alive is not None and not alive.deleted:
            db.session.commit()
            return jsonify({'message': '这份证书已经分享过了', 'post_id': alive.id,
                            'existed': True, 'is_public': bool(display.is_public)}), 200
        display.share_post_id = None

    item = _public_cert_item(kind, cert)
    data = request.get_json(silent=True) or {}
    lines = [f'> 来自为学空间·我的证书（{CERT_KIND_LABELS.get(kind, kind)}）', '',
             f'**{item["title"]}**', '']
    for label, value in (('详情', item.get('subtitle')),
                         ('获证时间', (item.get('earned_at') or '')[:10]),
                         ('系统编号', f'{item["serial_no"]}（站内可核验）'),
                         ('核验状态', item.get('verify_label'))):
        if value:
            lines.append(f'- {label}：{value}')
    note = str(data.get('note') or '').strip()[:500]
    if note:
        lines += ['', f'**我想说的话**：{note}']
    lines += ['', '（证书本体与佐证材料不随帖外发，可在「我的证书」里查看）']

    from api.community import sync_to_community   # v8.2：原 utils.community_bridge，已归位 community 域
    post = sync_to_community(
        actor_id=user.id,
        category='experience',
        title=f'[荣誉证书] {item["title"]}',
        content='\n'.join(lines),
        tags=CERT_KIND_LABELS.get(kind, kind),
        anonymous=bool(data.get('anonymous')),
    )
    display.is_public = True
    display.share_post_id = post.id
    db.session.commit()

    # 通知是旁路：帖已发成、库已落，写挂不能反过来把分享报成失败（同 v7.12 AI 出题那次教训）
    try:
        create_notification(user.id, '证书已分享到社区',
                            f'「{item["title"]}」已发布为社区经验帖，同时公开在证书广场。',
                            type='success', related_type='community_post', related_id=post.id)
    except Exception:
        db.session.rollback()
        logger.exception('[learning] 证书分享通知创建失败 post_id=%s', post.id)
    return jsonify({'message': '已分享到社区中心', 'post_id': post.id, 'is_public': True}), 201