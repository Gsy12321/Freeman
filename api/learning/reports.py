"""自我学习模块 拆分产物（v8.0 Phase A）：子域 reports。

整段搬移自 api/learning_routes.py L1232-L1301（4 个端点），逻辑/URL/装饰器零改动；
共享 import 与跨子域 helper 经 _shared 的 __all__ 一次取全。
"""
from api.learning._shared import *  # noqa: F401,F403


def _report_daily_payload(user_id, days):
    """每日学习记录明细（按 user_id 参数化）"""
    cutoff = utcnow() - __import__('datetime').timedelta(days=days)

    logs = StudyLog.query.filter_by(user_id=user_id) \
        .filter(StudyLog.studied_at >= cutoff) \
        .order_by(StudyLog.studied_at.desc()).all()

    return [{
        'id': l.id, 'log_type': l.log_type, 'reference_id': l.reference_id,
        'total_questions': l.total_questions, 'correct_count': l.correct_count,
        'score_ratio': l.score_ratio, 'time_spent_sec': l.time_spent_sec,
        'studied_at': iso_local(l.studied_at),
    } for l in logs]

def _resolve_report_target(uid):
    """公开报告访问控制：本人直返；他人需 user.is_study_report_public=True。
    返回 (target_user, error_response)；error_response 非 None 时直接返回它。"""
    user = verify_token()
    if not user:
        return None, (jsonify({'message': '未登录'}), 401)
    if uid == user.id:
        return user, None
    target = db.session.get(User, uid)
    if not target:
        return None, (jsonify({'message': '用户不存在'}), 404)
    if not target.is_study_report_public:
        return None, (jsonify({'message': '该用户未公开学习报告'}), 403)
    return target, None

@api_learning_bp.route('/learning/report/overview', methods=['GET'])
def api_report_overview():
    """学习概览：最近 30 天聚合 + 统计指标"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    days = int(request.args.get('days', 30))
    return jsonify(_report_overview_payload(user.id, days))

@api_learning_bp.route('/learning/report/<int:uid>/overview', methods=['GET'])
def api_report_overview_public(uid):
    """查看指定用户的学习概览：本人或对方开启"学习报告公开"时可用"""
    target, err = _resolve_report_target(uid)
    if err:
        return err
    days = int(request.args.get('days', 30))
    return jsonify(_report_overview_payload(target.id, days))

@api_learning_bp.route('/learning/report/daily', methods=['GET'])
def api_report_daily():
    """最近 N 天的每日学习记录明细（含错题/练习详情）"""
    user = verify_token()
    if not user:
        return jsonify({'message': '未登录'}), 401
    days = int(request.args.get('days', 30))
    return jsonify(_report_daily_payload(user.id, days))

@api_learning_bp.route('/learning/report/<int:uid>/daily', methods=['GET'])
def api_report_daily_public(uid):
    """查看指定用户的每日学习明细：本人或对方开启"学习报告公开"时可用"""
    target, err = _resolve_report_target(uid)
    if err:
        return err
    days = int(request.args.get('days', 30))
    return jsonify(_report_daily_payload(target.id, days))