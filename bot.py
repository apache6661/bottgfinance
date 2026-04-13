#!/usr/bin/env python3
"""
💰 Finance Tracker Bot
Telegram бот для учёта доходов и расходов
с аналитикой и графиками.

Установка зависимостей:
  pip install python-telegram-bot matplotlib pandas python-dotenv

Запуск:
  python bot.py
"""

import os
import sqlite3
import logging
from datetime import datetime
from io import BytesIO
from dotenv import load_dotenv

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import matplotlib.patches as mpatches
import pandas as pd

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application, CommandHandler, CallbackQueryHandler,
    MessageHandler, ConversationHandler, ContextTypes, filters
)

load_dotenv()
BOT_TOKEN = os.getenv("BOT_TOKEN")

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO
)
logger = logging.getLogger(__name__)

# ── Состояния диалога ─────────────────────────────────────────────────────────────────────────────────
CHOOSE_CATEGORY, ENTER_AMOUNT, ENTER_COMMENT = range(3)

# ── Категории ───────────────────────────────────────────────────────────────────────────────────
EXPENSE_CATEGORIES = [
    "🍔 Еда", "🚗 Транспорт", "🎮 Развлечения",
    "🏠 ЖКХ", "💊 Здоровье", "👗 Одежда", "📦 Другое"
]
INCOME_CATEGORIES = [
    "💼 Зарплата", "🎁 Подарок", "📈 Инвестиции",
    "💻 Фриланс", "📦 Другое"
]

# ── База данных ────────────────────────────────────────────────────────────────────────────────────
def init_db():
    conn = sqlite3.connect("finance.db")
    c = conn.cursor()
    c.execute("""
        CREATE TABLE IF NOT EXISTS transactions (
            id        INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id   INTEGER NOT NULL,
            type      TEXT    NOT NULL,
            category  TEXT    NOT NULL,
            amount    REAL    NOT NULL,
            comment   TEXT    DEFAULT '',
            created_at TEXT   NOT NULL
        )
    """)
    conn.commit()
    conn.close()

def save_transaction(user_id, tx_type, category, amount, comment=''):
    conn = sqlite3.connect("finance.db")
    c = conn.cursor()
    c.execute(
        "INSERT INTO transactions (user_id, type, category, amount, comment, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (user_id, tx_type, category, amount, comment,
         datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    )
    conn.commit()
    conn.close()

def get_transactions(user_id, days=30):
    conn = sqlite3.connect("finance.db")
    c = conn.cursor()
    c.execute(
        "SELECT * FROM transactions WHERE user_id=? "
        "AND created_at >= date('now', ?) ORDER BY created_at DESC",
        (user_id, f"-{days} days")
    )
    rows = c.fetchall()
    conn.close()
    return rows

def get_stats(user_id, days=30):
    rows = get_transactions(user_id, days)
    income = sum(r[4] for r in rows if r[2] == 'income')
    expense = sum(r[4] for r in rows if r[2] == 'expense')
    return income, expense, rows

# ── Главное меню ───────────────────────────────────────────────────────────────────────────────────
def main_keyboard():
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("📥 Приход", callback_data="income"),
            InlineKeyboardButton("📤 Расход", callback_data="expense"),
        ],
        [
            InlineKeyboardButton("📊 Аналитика", callback_data="analytics"),
            InlineKeyboardButton("📋 История",   callback_data="history"),
        ],
        [
            InlineKeyboardButton("🗑 Удалить последнее", callback_data="delete_last"),
        ]
    ])

# ── /start ─────────────────────────────────────────────────────────────────────────────────────
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    name = update.effective_user.first_name
    text = (
        f"👋 Привет, {name}!\n\n"
        "Я твой личный 💰 *финансовый помощник*.\n\n"
        "Что умею:\n"
        "• 📥 Записывать *доходы* с категориями\n"
        "• 📤 Записывать *расходы* с категориями\n"
        "• 📊 Строить *графики* и давать аналитику\n"
        "• 📋 Показывать *историю* операций\n\n"
        "Нажми кнопку ниже 👇"
    )
    await update.message.reply_text(
        text, parse_mode='Markdown', reply_markup=main_keyboard()
    )

# ── Callback: выбор типа операции ─────────────────────────────────────────────────────────────────
async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data
    user_id = query.from_user.id

    if data in ('income', 'expense'):
        context.user_data['tx_type'] = data
        cats = INCOME_CATEGORIES if data == 'income' else EXPENSE_CATEGORIES
        label = 'дохода' if data == 'income' else 'расхода'
        buttons = []
        for cat in cats:
            buttons.append([InlineKeyboardButton(cat, callback_data=f'cat:{cat}')])
        buttons.append([InlineKeyboardButton('❌ Отмена', callback_data='cancel')])
        await query.edit_message_text(
            f'📂 Выбери категорию *{label}*:',
            parse_mode='Markdown',
            reply_markup=InlineKeyboardMarkup(buttons)
        )
        return CHOOSE_CATEGORY
    elif data == 'analytics':
        await send_analytics(query, user_id)
    elif data == 'history':
        await send_history(query, user_id)
    elif data == 'delete_last':
        await delete_last(query, user_id)
    elif data == 'cancel':
        await query.edit_message_text('❌ Операция отменена.', reply_markup=main_keyboard())
        context.user_data.clear()
        return ConversationHandler.END

# ── Callback: выбор категории ───────────────────────────────────────────────────────────────────
async def choose_category(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data
    if data == 'cancel':
        await query.edit_message_text('❌ Отменено.', reply_markup=main_keyboard())
        return ConversationHandler.END
    category = data.replace('cat:', '')
    context.user_data['category'] = category
    tx_type = context.user_data.get('tx_type', 'expense')
    label = 'дохода' if tx_type == 'income' else 'расхода'
    await query.edit_message_text(
        f'💵 Введи сумму *{label}* в категории *{category}*:\n\n'
        '✏️ Просто напиши число, например: 1500.50',
        parse_mode='Markdown'
    )
    return ENTER_AMOUNT

# ── Ввод суммы ───────────────────────────────────────────────────────────────────────────────────────
async def enter_amount(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip().replace(',', '.')
    try:
        amount = float(text)
        if amount <= 0:
            raise ValueError
    except ValueError:
        await update.message.reply_text(
            '⚠️ Пожалуйста, введи корректную сумму (число > 0).\n'
            'Например: 1500 или 1500.50',
            parse_mode='Markdown'
        )
        return ENTER_AMOUNT
    context.user_data['amount'] = amount
    await update.message.reply_text(
        '💬 Добавь комментарий (необязательно)\n'
        '(или напиши *«-»* чтобы пропустить):',
        parse_mode='Markdown'
    )
    return ENTER_COMMENT

# ── Ввод комментария ─────────────────────────────────────────────────────────────────────────────────────
async def enter_comment(update: Update, context: ContextTypes.DEFAULT_TYPE):
    comment = update.message.text.strip()
    if comment == '-':
        comment = ''
    ud = context.user_data
    tx_type  = ud.get('tx_type', 'expense')
    category = ud.get('category', 'Другое')
    amount   = ud.get('amount', 0)
    user_id  = update.effective_user.id
    save_transaction(user_id, tx_type, category, amount, comment)
    sign  = '+' if tx_type == 'income' else '-'
    emoji = '💚' if tx_type == 'income' else '🔴'
    msg = (
        f'✅ *Записано!*\n\n'
        f'{emoji} {sign}{amount:,.2f} ₽\n'
        f'🏷️ {category}\n'
    )
    if comment:
        msg += f'💬 {comment}\n'
    msg += f'\n📅 {datetime.now().strftime("%d.%m.%Y %H:%M")}'
    context.user_data.clear()
    await update.message.reply_text(
        msg, parse_mode='Markdown', reply_markup=main_keyboard()
    )
    return ConversationHandler.END

# ── Аналитика + графики ───────────────────────────────────────────────────────────────────────────────────
async def send_analytics(query, user_id):
    income, expense, rows = get_stats(user_id, days=30)
    if not rows:
        await query.edit_message_text(
            '📊 Пока нет данных.\nДобавь несколько операций!',
            reply_markup=main_keyboard()
        )
        return
    balance = income - expense
    b_emoji = '🟢' if balance >= 0 else '🔴'
    text = (
        f'📊 *Аналитика за 30 дней*\n\n'
        f'💚 Доходы:  +{income:>10,.2f} ₽\n'
        f'🔴 Расходы: -{expense:>10,.2f} ₽\n'
        f'──────────────────\n'
        f'{b_emoji} Баланс:  {"+" if balance >= 0 else ""}{balance:>10,.2f} ₽\n'
    )
    exp_rows = [r for r in rows if r[2] == 'expense']
    if exp_rows:
        by_cat = {}
        for r in exp_rows:
            by_cat[r[3]] = by_cat.get(r[3], 0) + r[4]
        text += '\n📈 *Топ расходов:*\n'
        for cat, amt in sorted(by_cat.items(), key=lambda x: -x[1])[:5]:
            pct = amt / expense * 100 if expense else 0
            text += f'  {cat}: {amt:,.0f} ₽ ({pct:.0f}%)\n'
    await query.message.reply_text(text, parse_mode='Markdown')

    # Генерация графиков
    fig, axes = plt.subplots(1, 2, figsize=(12, 5))
    fig.patch.set_facecolor('#0f172a')
    COLORS = ['#3b82f6','#06b6d4','#8b5cf6','#ec4899','#f59e0b','#10b981','#ef4444']
    ax1 = axes[0]
    ax1.set_facecolor('#1e293b')
    by_cat = {}
    for r in exp_rows:
        by_cat[r[3]] = by_cat.get(r[3], 0) + r[4]
    if by_cat:
        labels = list(by_cat.keys())
        values = list(by_cat.values())
        wedge_props = {'linewidth': 2, 'edgecolor': '#0f172a'}
        ax1.pie(values, labels=None, colors=COLORS[:len(values)],
                autopct='%1.0f%%', pctdistance=0.75,
                wedgeprops=wedge_props,
                textprops={'color': 'white', 'fontsize': 9})
        ax1.set_title('Расходы по категориям', color='white', fontsize=13, pad=15)
        patches = [mpatches.Patch(color=COLORS[i], label=labels[i])
                   for i in range(len(labels))]
        ax1.legend(handles=patches, loc='lower center',
                   bbox_to_anchor=(0.5, -0.2), ncol=2, fontsize=8,
                   labelcolor='white', facecolor='#1e293b', edgecolor='#334155')
    ax2 = axes[1]
    ax2.set_facecolor('#1e293b')
    ax2.tick_params(colors='white')
    df = pd.DataFrame(rows, columns=['id','uid','type','cat','amount','comment','dt'])
    df['dt'] = pd.to_datetime(df['dt']).dt.date
    df_inc = df[df['type'] == 'income'].groupby('dt')['amount'].sum()
    df_exp = df[df['type'] == 'expense'].groupby('dt')['amount'].sum()
    all_dates = sorted(set(df['dt'].unique()))
    if all_dates:
        inc_vals = [df_inc.get(d, 0) for d in all_dates]
        exp_vals = [df_exp.get(d, 0) for d in all_dates]
        x = range(len(all_dates))
        width = 0.35
        ax2.bar([i - width/2 for i in x], inc_vals, width,
                label='Доход', color='#10b981', alpha=0.85, linewidth=0)
        ax2.bar([i + width/2 for i in x], exp_vals, width,
                label='Расход', color='#ef4444', alpha=0.85, linewidth=0)
        ax2.set_xticks(list(x))
        ax2.set_xticklabels([d.strftime('%d.%m') for d in all_dates],
                            rotation=45, ha='right', color='white', fontsize=8)
        ax2.set_title('Доходы vs Расходы по дням', color='white', fontsize=13, pad=15)
        ax2.legend(facecolor='#1e293b', edgecolor='#334155', labelcolor='white')
        ax2.grid(axis='y', color='#334155', linestyle='--', alpha=0.5)
    plt.tight_layout(pad=2.0)
    buf = BytesIO()
    plt.savefig(buf, format='png', dpi=130, facecolor=fig.get_facecolor())
    buf.seek(0)
    plt.close()
    await query.message.reply_photo(buf, caption='📊 Графики за 30 дней')
    await query.edit_message_reply_markup(reply_markup=main_keyboard())

# ── История ──────────────────────────────────────────────────────────────────────────────────────────────────
async def send_history(query, user_id):
    _, __, rows = get_stats(user_id, days=30)
    if not rows:
        await query.edit_message_text(
            '📋 История пуста.\nДобавь первую операцию!',
            reply_markup=main_keyboard()
        )
        return
    text = '📋 *Последние 10 операций:*\n\n'
    for r in rows[:10]:
        sign  = '+' if r[2] == 'income' else '-'
        emoji = '💚' if r[2] == 'income' else '🔴'
        text += f'{emoji} {sign}{r[4]:,.0f} ₽ — {r[3]}\n'
        if r[5]:
            text += f'   💬 {r[5]}\n'
        text += f'   📅 {r[6][:10]}\n\n'
    await query.edit_message_text(
        text, parse_mode='Markdown', reply_markup=main_keyboard()
    )

# ── Удалить последнее ─────────────────────────────────────────────────────────────────────────────────────
async def delete_last(query, user_id):
    conn = sqlite3.connect('finance.db')
    c = conn.cursor()
    c.execute(
        'SELECT id, type, amount, category FROM transactions '
        'WHERE user_id=? ORDER BY id DESC LIMIT 1',
        (user_id,)
    )
    row = c.fetchone()
    if row:
        c.execute('DELETE FROM transactions WHERE id=?', (row[0],))
        conn.commit()
        sign = '+' if row[1] == 'income' else '-'
        await query.edit_message_text(
            f'🗑 Удалено: {sign}{row[2]:,.0f} ₽ — {row[3]}',
            reply_markup=main_keyboard()
        )
    else:
        await query.edit_message_text(
            '📭 Нет операций для удаления.',
            reply_markup=main_keyboard()
        )
    conn.close()

# ── /help ──────────────────────────────────────────────────────────────────────────────────────────
async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = (
        '📖 *Команды бота:*\n\n'
        '/start  — Главное меню\n'
        '/help   — Эта справка\n\n'
        '*Кнопки меню:*\n'
        '📥 Приход — записать доход\n'
        '📤 Расход — записать расход\n'
        '📊 Аналитика — статистика + графики\n'
        '📋 История — последние 10 операций\n'
        '🗑 Удалить последнее — удалить запись'
    )
    await update.message.reply_text(
        text, parse_mode='Markdown', reply_markup=main_keyboard()
    )

# ── Неизвестные сообщения ─────────────────────────────────────────────────────────────────────────────────────
async def unknown(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        '🤔 Используй кнопки меню или /help',
        reply_markup=main_keyboard()
    )

# ── Запуск ────────────────────────────────────────────────────────────────────────────────────────────────────
def main():
    init_db()
    app = Application.builder().token(BOT_TOKEN).build()
    conv_handler = ConversationHandler(
        entry_points=[CallbackQueryHandler(button_handler,
                      pattern='^(income|expense|analytics|history|delete_last|cancel)$')],
        states={
            CHOOSE_CATEGORY: [CallbackQueryHandler(choose_category,
                              pattern='^(cat:|cancel)')],
            ENTER_AMOUNT:    [MessageHandler(filters.TEXT & ~filters.COMMAND, enter_amount)],
            ENTER_COMMENT:   [MessageHandler(filters.TEXT & ~filters.COMMAND, enter_comment)],
        },
        fallbacks=[CommandHandler('start', start)],
    )
    app.add_handler(CommandHandler('start', start))
    app.add_handler(CommandHandler('help',  help_cmd))
    app.add_handler(conv_handler)
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, unknown))
    logger.info('🤖 Бот запущен!')
    app.run_polling(allowed_updates=Update.ALL_TYPES)

if __name__ == '__main__':
    main()