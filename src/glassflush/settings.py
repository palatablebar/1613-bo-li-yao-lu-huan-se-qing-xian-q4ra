from .furnace_orders.contracts import Field

EXPOSURE_UNIT = '待隔离过渡料吨数'
TITLE = '玻璃窑炉换色清线'
ROLE = '玻璃工厂换色班长'
OBJECT = '换色炉次'
TARGET = '确认清线耗时小时'
ALGORITHM = '分层 Kaplan–Meier'
MODE = 'time'
IS_SURVIVAL = True
MODEL_EPOCH = 'glassflush-1.0'
REGIONS = ('北一窑', '北二窑', '南试验窑')
SIGNAL_NAMES = ('residence_hours', 'chromatic_tail', 'carryover_ratio', 'legacy_change_age', 'streak_under_pull')
RAW_EXPLAIN_INDEX = (None, None, 3, None, None)
RESOURCE = '质检班组小时'
DEFAULT_BUDGET = 26
ACTION = '预留清线窗口'
MANUAL_ACTION = '检查过渡料单'
NORMAL_ACTION = '按原计划'
WORKFLOW = '未得到稳定化验结果的炉次保留为右截尾，过渡料隔离到签样结束。'
PLACEMENT_MODE = 'context_lock'
POOL_LIMIT = 2
SEPARATE_CONTEXTS = True
HAS_WORKBENCH = False
SAMPLE_NAME = 'glassflush_register.csv'

FIELDS = (
    Field('batch_mass', '窑内玻璃', '吨', 24, 200, False),
    Field('pull', '小时拉引量', '吨', 2, 18, False),
    Field('color_gap', '配方色差', '度', 1, 45, False),
    Field('cullet', '回用碎玻璃', '%', 0, 55, False),
    Field('last_change', '距上次换色', '天', 1, 27, False),
    Field('streak', '近批条纹', '条', 0, 18, True),
)
