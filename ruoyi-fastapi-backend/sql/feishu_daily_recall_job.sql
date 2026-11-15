-- 飞书前一天消息撤回任务
-- 每天凌晨3点（Asia/Shanghai）执行：按消息创建时间查询前一天已发送的飞书消息并逐条撤回
-- MySQL / PostgreSQL 均可执行；任务状态默认为正常（0），可在“定时任务管理”页面暂停
insert into sys_job (
    job_name, job_group, job_store, job_executor, invoke_target,
    job_args, job_kwargs, cron_expression, time_zone,
    misfire_grace_time, coalesce, max_instances, status,
    create_by, create_time, update_by, update_time, remark
)
select
    '飞书前一天消息撤回', 'default', 'default', 'default',
    'module_task.feishu_task.recall_previous_day_messages',
    '[]', '{}', '0 0 3 * * ?', 'Asia/Shanghai',
    1, false, 1, '0',
    'admin', current_timestamp, '', null,
    '每天凌晨3点撤回前一天发送的所有飞书应用消息'
from (select 1) as dummy
where not exists (
    select 1 from sys_job
    where job_name = '飞书前一天消息撤回' and job_group = 'default'
);
