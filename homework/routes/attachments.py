"""作业中心 拆分产物（v8.0 Phase A）：子域 attachments。

整段搬移自 homework/routes.py L1970-L2064（4 个端点），逻辑/URL/装饰器零改动；
共享 import 与跨子域 helper 经 _shared 的 __all__ 一次取全。
"""
from homework.routes._shared import *  # noqa: F401,F403


# ═══════════════════════ 附件下载（鉴权：本人 / 创建教师）═══════════════════════

@homework_bp.route('/homeworks/<int:hw_id>/attachment', methods=['GET'])
def api_attachment(hw_id):
    user, err = require_login()
    if err:
        return err
    hw = db.session.get(Homework, hw_id)
    if not hw:
        return jsonify({'message': '作业不存在'}), 404
    sub_id = request.args.get('submission_id', type=int)
    sub = db.session.get(HomeworkSubmission, sub_id) if sub_id else _my_submission(hw, user.id)
    if not sub or sub.homework_id != hw.id:
        return jsonify({'message': '提交不存在'}), 404
    # v5.5：互评人可下载被评提交的附件（匿名评审所需）
    is_reviewer = HomeworkPeerReview.query.filter_by(
        submission_id=sub.id, reviewer_id=user.id).first() is not None
    if not (user.is_teacher() and hw.teacher_id == user.id) \
            and sub.student_id != user.id and not is_reviewer:
        return jsonify({'message': '无权下载该附件'}), 403
    att = sub.attachment_json or {}
    if not att.get('stored_name'):
        return jsonify({'message': '无附件'}), 404
    # v5.20 批注画布需内联显示图片/PDF：?inline=1 时不强制下载（mimetype 由扩展名推断）
    inline = request.args.get('inline', type=int) == 1
    if inline:
        return send_from_directory(_UPLOAD_DIR, att['stored_name'])
    return send_from_directory(_UPLOAD_DIR, att['stored_name'],
                               as_attachment=True, download_name=att.get('filename'))

# ═══════════════════════ 教师参考资料（上传/删除/下载）═══════════════════════

@homework_bp.route('/homeworks/<int:hw_id>/reference', methods=['POST'])
def api_reference_upload(hw_id):
    user, err = require_teacher()
    if err:
        return err
    hw, err = _get_own_homework(user, hw_id)
    if err:
        return err
    f = request.files.get('file')
    if not f or not f.filename:
        return jsonify({'message': '请选择文件'}), 400
    try:
        stored, size = _save_upload(f, 'hwref')
    except ValueError as e:
        return jsonify({'message': str(e)}), 400
    old = (hw.reference_json or {}).get('stored_name')
    if old and old != stored:   # 覆盖旧资料：清理磁盘文件，避免孤儿堆积
        try:
            os.remove(os.path.join(_UPLOAD_DIR, old))
        except OSError:
            pass
    hw.reference_json = {'filename': f.filename[:200], 'stored_name': stored, 'size': size,
                         'ext': os.path.splitext(f.filename)[1].lower()}
    db.session.commit()
    return jsonify({'message': '参考资料已上传', 'reference': hw.reference_meta(),
                    'homework': hw.to_dict(for_teacher=True)})

@homework_bp.route('/homeworks/<int:hw_id>/reference', methods=['DELETE'])
def api_reference_delete(hw_id):
    user, err = require_teacher()
    if err:
        return err
    hw, err = _get_own_homework(user, hw_id)
    if err:
        return err
    old = (hw.reference_json or {}).get('stored_name')
    if old:
        try:
            os.remove(os.path.join(_UPLOAD_DIR, old))
        except OSError:
            pass
    hw.reference_json = None
    db.session.commit()
    return jsonify({'message': '参考资料已删除', 'homework': hw.to_dict(for_teacher=True)})

@homework_bp.route('/homeworks/<int:hw_id>/reference', methods=['GET'])
def api_reference_download(hw_id):
    user, err = require_login()
    if err:
        return err
    hw = db.session.get(Homework, hw_id)
    if not hw or hw.status == HomeworkStatusEnum.DRAFT:
        return jsonify({'message': '作业不存在'}), 404
    if not ((user.is_teacher() and hw.teacher_id == user.id) or _in_roster(hw, user.id)):
        return jsonify({'message': '无权下载该资料'}), 403
    ref = hw.reference_json or {}
    if not ref.get('stored_name'):
        return jsonify({'message': '无参考资料'}), 404
    return send_from_directory(_UPLOAD_DIR, ref['stored_name'], as_attachment=True,
                               download_name=ref.get('filename'))