-- 智能体分类菜单
-- 目录"智能体分类" + 子菜单"CASE-nanobot智能体"（页面内含 3 个智能体：content-builder / deep-research / text-to-sql）

-- 1. 一级目录：智能体分类
insert into sys_menu (
    menu_name, parent_id, order_num, path, component, query, route_name,
    is_frame, is_cache, menu_type, visible, status, perms, icon,
    create_by, create_time, update_by, update_time, remark
)
select
    '智能体分类', 0, 40, 'agent', '', '', '',
    1, 0, 'M', '0', '0', '', 'component',
    'admin', current_timestamp, '', null, '智能体分类目录（CASE-nanobot）'
from (select 1) as dummy
where not exists (
    select 1 from sys_menu where menu_name = '智能体分类' and parent_id = 0
);

-- 2. 二级菜单：CASE-nanobot智能体（复用 agent/index 页面，页面内可单独选择 3 个智能体测试）
insert into sys_menu (
    menu_name, parent_id, order_num, path, component, query, route_name,
    is_frame, is_cache, menu_type, visible, status, perms, icon,
    create_by, create_time, update_by, update_time, remark
)
select
    'CASE-nanobot智能体',
    (select menu_id from sys_menu where menu_name = '智能体分类' and parent_id = 0 limit 1),
    1, 'nanobot', 'agent/index', '', '',
    1, 0, 'C', '0', '0', '', 'robot',
    'admin', current_timestamp, '', null, 'nanobot 智能体测试页（内容创作/深度研究/SQL查询）'
from (select 1) as dummy
where not exists (
    select 1 from sys_menu
    where menu_name = 'CASE-nanobot智能体'
      and parent_id = (select menu_id from sys_menu where menu_name = '智能体分类' and parent_id = 0 limit 1)
);
