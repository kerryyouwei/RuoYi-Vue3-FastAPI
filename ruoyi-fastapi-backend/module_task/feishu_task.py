"""飞书消息清理定时任务。"""

from datetime import timedelta

from sqlalchemy import select, update

from config.database import DataSourceRegistry
from config.env import FeishuNotifyConfig
from module_stock.entity.do.stock_paper_do import StockFeishuMessage
from module_stock.service.stock_feishu_notification_service import FeishuNotificationService
from utils.log_util import logger
from utils.time_util import TimezoneUtil


async def recall_previous_day_messages() -> None:
    """每天凌晨撤回前一天发送的全部飞书消息。"""
    task_logger = logger.bind(task_name='recall_previous_day_messages')
    if not FeishuNotifyConfig.feishu_notify_enabled:
        task_logger.warning('飞书通知未启用，跳过前一天消息撤回')
        return

    today = TimezoneUtil.to_business_time(TimezoneUtil.utc_now()).date()
    yesterday = today - timedelta(days=1)
    start_time, end_time = TimezoneUtil.local_date_range_to_utc(yesterday, today)
    task_logger.bind(
        target_date=yesterday.isoformat(),
        start_time=start_time.isoformat(),
        end_time=end_time.isoformat(),
    ).info('前一天飞书消息撤回任务开始执行')

    total_count = 0
    recalled_count = 0
    failed_count = 0
    skipped_count = 0

    async with DataSourceRegistry.session() as db:
        stmt = (
            select(StockFeishuMessage)
            .where(
                StockFeishuMessage.recall_status == 'sent',
                StockFeishuMessage.create_time >= start_time,
                StockFeishuMessage.create_time < end_time,
            )
            .order_by(StockFeishuMessage.id.asc())
        )
        messages = (await db.execute(stmt)).scalars().all()
        total_count = len(messages)
        task_logger.bind(total_count=total_count).info(f'查询到{total_count}条前一天待撤回飞书消息')

        for message in messages:
            if not message.message_id:
                skipped_count += 1
                await db.execute(
                    update(StockFeishuMessage)
                    .where(StockFeishuMessage.id == message.id)
                    .values(recall_status='failed', recall_reason='飞书消息凭据缺少message_id')
                )
                await db.commit()
                task_logger.bind(record_id=message.id).warning('飞书消息凭据缺少message_id，跳过撤回')
                continue

            recall_result = await FeishuNotificationService.recall_message(message.message_id)
            values: dict[str, object] = {}
            if recall_result.ok:
                recalled_count += 1
                values.update(
                    recall_status='recalled',
                    recall_reason=f'定时撤回{yesterday.isoformat()}发送的消息',
                    recalled_at=TimezoneUtil.utc_now(),
                )
            else:
                failed_count += 1
                values.update(
                    recall_status='failed',
                    recall_reason=(recall_result.error_message or '飞书消息撤回失败')[:500],
                )
            await db.execute(
                update(StockFeishuMessage).where(StockFeishuMessage.id == message.id).values(**values)
            )
            await db.commit()

    task_logger.bind(
        target_date=yesterday.isoformat(),
        total_count=total_count,
        recalled_count=recalled_count,
        failed_count=failed_count,
        skipped_count=skipped_count,
    ).info('前一天飞书消息撤回任务执行完成')
