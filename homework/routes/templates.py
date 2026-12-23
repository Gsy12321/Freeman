"""作业中心 拆分产物（v8.0 Phase A）：子域 templates。

整段搬移自 homework/routes.py L257-L2902（18 个端点），逻辑/URL/装饰器零改动；
共享 import 与跨子域 helper 经 _shared 的 __all__ 一次取全。
"""
from homework.routes._shared import *  # noqa: F401,F403


def _clean_rubric_dimensions(raw):
    """校验/清洗量规维度；返回 (cleaned_list, err_str)。

    元素：{label:str, max_score:float>=0, levels:[{score:float, desc:str}]}；levels 可选。
    """
    if not isinstance(raw, list) or not raw:
        return None, 'dimensions 须为非空列表'
    cleaned = []
    for d in raw:
        if not isinstance(d, dict):
            return None, '维度元素须为对象 {label, max_score, levels?}'
        label = str(d.get('label') or '').strip()[:60]
        if not label:
            return None, '维度 label 不能为空'
        try:
            mx = float(d.get('max_score'))
        except (TypeError, ValueError):
            return None, f'维度「{label}」max_score 须为数字'
        if mx < 0:
            return None, f'维度「{label}」max_score 不能为负'
        levels = []
        lv = d.get('levels')
        if isinstance(lv, list):
            for x in lv:
                if not isinstance(x, dict):
                    continue
                try:
                    sv = float(x.get('score'))
                except (TypeError, ValueError):
                    return None, f'维度「{label}」描述语 score 须为数字'
                levels.append({'score': round(sv, 2), 'desc': str(x.get('desc') or '')[:200]})
        cleaned.append({'label': label, 'max_score': round(mx, 2), 'levels': levels})
    return cleaned, None

# ═══════════════════════ v5.8 作业模板与系列化 ═══════════════════════

def _get_own_template(user, tid):
    t = db.session.get(HomeworkTemplate, tid)
    if not t or t.teacher_id != user.id:
        return None, (jsonify({'message': '模板不存在'}), 404)
    return t, None

@homework_bp.route('/homeworks/templates', methods=['GET'])
def api_template_list():
    user, err = require_teacher()
    if err:
        return err
    items = HomeworkTemplate.query.filter_by(teacher_id=user.id) \
        .order_by(HomeworkTemplate.updated_at.desc()).all()
    return jsonify({'items': [t.to_dict() for t in items]})

@homework_bp.route('/homeworks/templates/preview', methods=['POST'])
@limiter.limit('20/minute')
def api_template_preview():
    """抽题预览：按当前配置试抽一次，返回题目、难度分布与题库可用量。"""
    user, err = require_teacher()
    if err:
        return err
    data = request.get_json(silent=True) or {}
    config = data.get('config') or {}
    filters = config.get('filters') or {}
    if not filters.get('major_id'):
        return jsonify({'message': '请先选择专业'}), 400
    try:
        config['count'] = max(1, min(int(config.get('count') or 5), 50))
    except (TypeError, ValueError):
        return jsonify({'message': '抽题数量须为 1~50 的整数'}), 400
    distribution = config.get('distribution')
    if distribution:
        if not isinstance(distribution, list):
            return jsonify({'message': '难度分布格式不正确'}), 400
        for slot in distribution:
            try:
                if int(slot.get('count', 0)) < 0:
                    raise ValueError
            except (TypeError, ValueError):
                return jsonify({'message': '难度分布数量须为非负整数'}), 400
    result = preview_template_questions(config)
    if not result['pool_total']:
        return jsonify({'message': '当前条件下题库没有匹配题目', **result}), 200
    return jsonify(result)

@homework_bp.route('/homeworks/templates', methods=['POST'])
@limiter.limit('6/minute')
def api_template_create():
    user, err = require_teacher()
    if err:
        return err
    data = request.get_json(silent=True) or {}
    title = (data.get('title') or '').strip()
    if not title:
        return jsonify({'message': '模板标题不能为空'}), 400
    t = HomeworkTemplate(teacher_id=user.id, title=title[:200],
                         description=(data.get('description') or '')[:2000],
                         config_json=data.get('config') or {},
                         settings_json=data.get('settings') or {},
                         roster_json=data.get('roster') or [])
    db.session.add(t)
    db.session.commit()
    return jsonify({'message': '模板已创建', 'template': t.to_dict()}), 201

@homework_bp.route('/homeworks/templates/<int:tid>', methods=['GET'])
def api_template_detail(tid):
    user, err = require_teacher()
    if err:
        return err
    t, err = _get_own_template(user, tid)
    if err:
        return err
    return jsonify({'template': t.to_dict()})

@homework_bp.route('/homeworks/templates/<int:tid>', methods=['PUT'])
def api_template_update(tid):
    user, err = require_teacher()
    if err:
        return err
    t, err = _get_own_template(user, tid)
    if err:
        return err
    data = request.get_json(silent=True) or {}
    if 'title' in data:
        t.title = (data.get('title') or t.title).strip()[:200]
    if 'description' in data:
        t.description = (data.get('description') or '')[:2000]
    if 'config' in data:
        t.config_json = data.get('config') or {}
    if 'settings' in data:
        t.settings_json = data.get('settings') or {}
    if 'roster' in data:
        t.roster_json = data.get('roster') or []
    db.session.commit()
    return jsonify({'message': '已更新', 'template': t.to_dict()})

@homework_bp.route('/homeworks/templates/<int:tid>', methods=['DELETE'])
def api_template_delete(tid):
    user, err = require_teacher()
    if err:
        return err
    t, err = _get_own_template(user, tid)
    if err:
        return err
    # 若有系列在用，拒绝删除
    if HomeworkSeries.query.filter_by(template_id=t.id).first():
        return jsonify({'message': '该模板被作业系列引用，无法删除'}), 400
    db.session.delete(t)
    db.session.commit()
    return jsonify({'message': '已删除'})

@homework_bp.route('/homeworks/templates/<int:tid>/generate', methods=['POST'])
def api_template_generate(tid):
    """从模板立即生成一份作业草稿（手动，不关联系列）。"""
    user, err = require_teacher()
    if err:
        return err
    t, err = _get_own_template(user, tid)
    if err:
        return err
    hw, err = generate_homework_from_template(t, user.id, publish=False)
    if err:
        return jsonify({'message': err}), 400
    return jsonify({'message': '已生成作业草稿', 'homework': hw.to_dict(for_teacher=True)}), 201

# ── 作业系列 ──

def _get_own_series(user, sid):
    s = db.session.get(HomeworkSeries, sid)
    if not s or s.teacher_id != user.id:
        return None, (jsonify({'message': '系列不存在'}), 404)
    return s, None

@homework_bp.route('/homeworks/series', methods=['GET'])
def api_series_list():
    user, err = require_teacher()
    if err:
        return err
    items = HomeworkSeries.query.filter_by(teacher_id=user.id) \
        .order_by(HomeworkSeries.created_at.desc()).all()
    return jsonify({'items': [s.to_dict() for s in items]})

@homework_bp.route('/homeworks/series', methods=['POST'])
@limiter.limit('3/minute')
def api_series_create():
    user, err = require_teacher()
    if err:
        return err
    data = request.get_json(silent=True) or {}
    template_id = data.get('template_id')
    t = db.session.get(HomeworkTemplate, template_id)
    if not t or t.teacher_id != user.id:
        return jsonify({'message': '模板不存在'}), 404
    title = (data.get('title') or t.title).strip()[:200]
    start_at = parse_dt(data.get('start_at'))
    if not start_at:
        return jsonify({'message': '请指定首次发布时间'}), 400
    try:
        count = max(1, min(int(data.get('count', 5)), 30))
    except (TypeError, ValueError):
        count = 5
    try:
        interval_hours = max(1, int(data.get('interval_hours', 24)))
    except (TypeError, ValueError):
        interval_hours = 24
    s = HomeworkSeries(teacher_id=user.id, template_id=t.id, title=title,
                       description=(data.get('description') or '')[:2000],
                       start_at=start_at, interval_hours=interval_hours, count=count)
    db.session.add(s)
    db.session.commit()
    return jsonify({'message': '系列已创建（达到首次发布时间后自动生成作业）',
                    'series': s.to_dict()}), 201

@homework_bp.route('/homeworks/series/<int:sid>', methods=['GET'])
def api_series_detail(sid):
    user, err = require_teacher()
    if err:
        return err
    s, err = _get_own_series(user, sid)
    if err:
        return err
    return jsonify({'series': s.to_dict(include_homeworks=True)})

@homework_bp.route('/homeworks/series/<int:sid>', methods=['DELETE'])
def api_series_delete(sid):
    user, err = require_teacher()
    if err:
        return err
    s, err = _get_own_series(user, sid)
    if err:
        return err
    # 停止生成，已生成的作业保留
    s.status = HomeworkSeriesStatusEnum.PAUSED
    db.session.commit()
    return jsonify({'message': '系列已停止（已生成的作业保留）'})

@homework_bp.route('/homeworks/series/<int:sid>/start', methods=['POST'])
def api_series_start(sid):
    """手动启动系列（草稿→进行中），到达计划时间后由调度器生成。"""
    user, err = require_teacher()
    if err:
        return err
    s, err = _get_own_series(user, sid)
    if err:
        return err
    if s.status not in (HomeworkSeriesStatusEnum.DRAFT, HomeworkSeriesStatusEnum.PAUSED):
        return jsonify({'message': f'当前状态 {s.status} 不可启动'}), 400
    s.status = HomeworkSeriesStatusEnum.ACTIVE
    db.session.commit()
    return jsonify({'message': '系列已启动', 'series': s.to_dict()})

@homework_bp.route('/homeworks/series/<int:sid>/generate_now', methods=['POST'])
def api_series_generate_now(sid):
    """手动立即生成下一份作业（不等待计划时间）。"""
    user, err = require_teacher()
    if err:
        return err
    s, err = _get_own_series(user, sid)
    if err:
        return err
    if s.generated_count >= s.count:
        return jsonify({'message': '该系列已全部生成完毕'}), 400
    idx = s.generated_count
    hw, err = generate_homework_from_template(
        s.template, s.teacher_id, index=idx, publish=True, series_id=s.id)
    if err:
        return jsonify({'message': err}), 400
    s.generated_count += 1
    if s.generated_count >= s.count:
        s.status = HomeworkSeriesStatusEnum.COMPLETED
    db.session.commit()
    return jsonify({'message': f'第 {idx + 1}/{s.count} 份已生成',
                    'homework': hw.to_dict(for_teacher=True)}), 201

# ════════════════════ v5.15 评分量规 Rubric 库（教师可复用） ════════════════════

@homework_bp.route('/homeworks/rubrics', methods=['GET'])
def api_rubric_list():
    user, err = require_teacher()
    if err:
        return err
    rows = (HomeworkRubric.query.filter_by(teacher_id=user.id)
            .order_by(HomeworkRubric.id.desc()).all())
    items = []
    for rb in rows:
        d = rb.to_dict()
        d['homework_count'] = Homework.query.filter_by(rubric_id=rb.id).count()
        items.append(d)
    return jsonify({'items': items, 'total': len(items)})

@homework_bp.route('/homeworks/rubrics', methods=['POST'])
def api_rubric_create():
    user, err = require_teacher()
    if err:
        return err
    data = request.get_json(silent=True) or {}
    title = str(data.get('title') or '').strip()
    if not title:
        return jsonify({'message': '量规标题不能为空'}), 400
    dims, derr = _clean_rubric_dimensions(data.get('dimensions'))
    if derr:
        return jsonify({'message': derr}), 400
    rb = HomeworkRubric(teacher_id=user.id, title=title[:200],
                        description=str(data.get('description') or '')[:2000],
                        dimensions_json=dims)
    db.session.add(rb)
    db.session.commit()
    return jsonify({'message': '已创建', 'rubric': rb.to_dict()}), 201

@homework_bp.route('/homeworks/rubrics/<int:rid>', methods=['GET'])
def api_rubric_detail(rid):
    user, err = require_teacher()
    if err:
        return err
    rb = db.session.get(HomeworkRubric, rid)
    if not rb or rb.teacher_id != user.id:
        return jsonify({'message': '量规不存在'}), 404
    return jsonify(rb.to_dict())

@homework_bp.route('/homeworks/rubrics/<int:rid>', methods=['PUT'])
def api_rubric_update(rid):
    user, err = require_teacher()
    if err:
        return err
    rb = db.session.get(HomeworkRubric, rid)
    if not rb or rb.teacher_id != user.id:
        return jsonify({'message': '量规不存在'}), 404
    data = request.get_json(silent=True) or {}
    if 'title' in data:
        title = str(data.get('title') or '').strip()
        if not title:
            return jsonify({'message': '量规标题不能为空'}), 400
        rb.title = title[:200]
    if 'description' in data:
        rb.description = str(data.get('description') or '')[:2000]
    if 'dimensions' in data:
        dims, derr = _clean_rubric_dimensions(data.get('dimensions'))
        if derr:
            return jsonify({'message': derr}), 400
        rb.dimensions_json = dims
    db.session.commit()
    return jsonify({'message': '已保存', 'rubric': rb.to_dict()})

@homework_bp.route('/homeworks/rubrics/<int:rid>', methods=['DELETE'])
def api_rubric_delete(rid):
    user, err = require_teacher()
    if err:
        return err
    rb = db.session.get(HomeworkRubric, rid)
    if not rb or rb.teacher_id != user.id:
        return jsonify({'message': '量规不存在'}), 404
    # 解除引用：引用该量规的作业 rubric_id 置空（已存子提交 rubric_scores 保留供留档）
    for hw in Homework.query.filter_by(rubric_id=rb.id).all():
        hw.rubric_id = None
    db.session.delete(rb)
    db.session.commit()
    return jsonify({'message': '已删除'})