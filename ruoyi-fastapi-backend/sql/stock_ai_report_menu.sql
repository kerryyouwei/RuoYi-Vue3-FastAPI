-- 智能研报生成菜单
-- 挂在既有"股票管理"目录（menu_id = 121）下
insert into sys_menu (
    menu_name, parent_id, order_num, path, component, query, route_name,
    is_frame, is_cache, menu_type, visible, status, perms, icon,
    create_by, create_time, update_by, update_time, remark
)
select
    '智能研报生成', 121, 9, 'aiReport', 'stock/aiReport/index', '', '',
    1, 0, 'C', '0', '0', '', 'form',
    'admin', current_timestamp, '', null, 'DeepAgents 智能研报对话生成菜单'
from (select 1) as dummy
where not exists (
    select 1 from sys_menu where menu_name = '智能研报生成' and parent_id = 121
);
