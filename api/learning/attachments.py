"""自我学习模块 拆分产物（v8.0 Phase A）：子域 attachments。

整段搬移自 api/learning_routes.py L7808-L7903（4 个端点），逻辑/URL/装饰器零改动；
共享 import 与跨子域 helper 经 _shared 的 __all__ 一次取全。
"""
from api.learning._shared import *  # noqa: F401,F403


# 笔记配图内嵌仍限图片、≤5MB（统一白名单的子集）
_NOTE_IMAGE_EXTS = {'.png', '.jpg', '.jpeg', '.gif', '.webp'}

_NOTE_IMAGE_MAX_BYTES = 5 * 1024 * 1024

@api_learning_bp.route('/learning/upload', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_learning_upload():
    """笔记配图内嵌上传：仅限图片、单文件≤5MB，UUID 命名存入 uploads/，复用 /uploads 静态通道"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    file = request.files.get('file')
    if not file or not file.filename:
        return jsonify({'message': '请选择文件'}), 400
    ext = os.path.splitext(file.filename)[1].lower()
    if ext not in _NOTE_IMAGE_EXTS:
        return jsonify({'message': '仅支持 png/jpg/jpeg/gif/webp 图片'}), 400
    file.stream.seek(0, os.SEEK_END)
    size = file.stream.tell()
    file.stream.seek(0)
    if size > _NOTE_IMAGE_MAX_BYTES:
        return jsonify({'message': '图片大小不能超过 5MB'}), 400
    os.makedirs(_UPLOAD_DIR, exist_ok=True)
    name = f"note_{uuid.uuid4().hex}{ext}"
    file.save(os.path.join(_UPLOAD_DIR, name))
    return jsonify({'message': '已上传', 'url': f'/uploads/{name}', 'name': file.filename})

@api_learning_bp.route('/learning/attachments', methods=['POST'])
@limiter.limit(RateLimitConfig.DATA_WRITE)
def api_learning_attachment():
    """学习附件上传（v4.6）：文档/表格(csv/xls/xlsx)/压缩包/图片/视频/代码，≤50MB；
    传 note_id 时挂到本人笔记附件；否则仅落盘返回下载 url（供资料等场景引用）"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    file = request.files.get('file')
    try:
        stored, size = save_upload(file, 'learn_att', _UPLOAD_DIR)
    except ValueError as e:
        return jsonify({'message': str(e)}), 400
    note_id = (request.form.get('note_id') or '').strip()
    if note_id:
        note = db.session.get(StudyNote, int(note_id or 0))
        if not note or note.user_id != user.id:
            return jsonify({'message': '笔记不存在'}), 404
        if len(note.attachment_json or []) >= 9:
            return jsonify({'message': '单条笔记最多 9 个附件'}), 400
        atts = list(note.attachment_json or [])
        atts.append({'filename': file.filename, 'stored_name': stored, 'size': size,
                     'uploaded_at': utcnow().isoformat()})
        note.attachment_json = _normalize_attachments(atts)
        db.session.commit()
        return jsonify({'message': '附件已上传', 'attachments': len(atts),
                        'url': f'/learning/attachments/{note.id}/0/download'}), 201
    return jsonify({'message': '已上传', 'url': f'/uploads/{stored}',
                    'stored_name': stored, 'ext': os.path.splitext(file.filename)[1].lower(),
                    'name': file.filename, 'size': size}), 201

@api_learning_bp.route('/learning/attachments/<int:nid>/<int:idx>/download', methods=['GET'])
def api_learning_attachment_download(nid, idx):
    """笔记附件下载：本人全量；他人仅可下载已公开笔记的附件（只读）。"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    note = db.session.get(StudyNote, nid)
    if not note or (note.user_id != user.id and not note.is_public):
        return jsonify({'message': '无权下载该附件'}), 403
    atts = note.attachment_json or []
    if idx < 0 or idx >= len(atts):
        return jsonify({'message': '附件不存在'}), 404
    att = atts[idx]
    inline = request.args.get('inline') == '1'
    return send_from_directory(_UPLOAD_DIR, os.path.basename(att.get('stored_name') or ''),
                               as_attachment=not inline,
                               download_name=att.get('name') or att.get('filename'))

@api_learning_bp.route('/learning/attachments/<int:nid>/<int:idx>', methods=['DELETE'])
def api_learning_attachment_delete(nid, idx):
    """删除本人笔记附件"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    note = db.session.get(StudyNote, nid)
    if not note or note.user_id != user.id:
        return jsonify({'message': '笔记不存在'}), 404
    atts = list(note.attachment_json or [])
    if idx < 0 or idx >= len(atts):
        return jsonify({'message': '附件不存在'}), 404
    atts.pop(idx)
    note.attachment_json = atts
    db.session.commit()
    return jsonify({'message': '已删除附件', 'attachments': len(atts)})