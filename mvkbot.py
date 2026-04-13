import discord
from discord.ext import commands
from discord.ui import Button, View, Modal, TextInput
import asyncio
import os
import random
import aiohttp
import sqlite3
import uuid
from datetime import datetime, timedelta

intents = discord.Intents.default()
intents.message_content = True
intents.members = True
intents.guilds = True
intents.voice_states = True

bot = commands.Bot(command_prefix="!", intents=intents)

# ================= НАСТРОЙКИ (ЗАМЕНИ НА СВОИ) =================
GUILD_ID = 1448996003033387092              # ID твоего сервера
CATEGORY_ID = 1448996181626720276           # ID категории для тикетов
LOG_CHANNEL_ID = 1449012331852857414        # ID канала для логов тикетов
TICKET_CREATOR_CHANNEL_ID = 1448996289567260794  # ID канала, где будет кнопка
MOD_REQUESTS_CHANNEL_ID = 1448996297997811802  # ID канала для заявок на роли
DELETE_DELAY_SECONDS = 1800  # 30 секунд для теста

# КАНАЛЫ ДЛЯ ЛОГОВ СЕРВЕРА
LOG_MODERATION_CHANNEL_ID = 1449007736414273597   # Логи выдачи/снятия ролей
LOG_MEMBERS_CHANNEL_ID = 1448996359440040158     # Логи входа/выхода с сервера
LOG_MESSAGES_CHANNEL_ID = 1448996352536350914    # Логи удалённых/изменённых сообщений
LOG_VOICE_CHANNEL_ID = 1448996355933732956       # Логи голосовой активности

MOD_ROLE_IDS = [
1457135811408691453,
1448996048033808414,
1490431892305219604,
1488614777000300706,
1452259647925784616,
1448996046725316688

]        # ID роли модератора

BAN_ROLE_ID = 1448996170213888030           # ID роли для бана
# ==============================================================

# ================= БАЗА ДАННЫХ ДЛЯ /voicestats =================
conn = sqlite3.connect("voice_stats.db")
cursor = conn.cursor()

cursor.execute("""
    CREATE TABLE IF NOT EXISTS voice_stats (
        user_id INTEGER,
        guild_id INTEGER,
        total_seconds INTEGER DEFAULT 0,
        PRIMARY KEY (user_id, guild_id)
    )
""")
conn.commit()

voice_sessions = {}

def add_voice_time(user_id: int, guild_id: int, seconds: int):
    cursor.execute("""
        INSERT INTO voice_stats (user_id, guild_id, total_seconds)
        VALUES (?, ?, ?)
        ON CONFLICT(user_id, guild_id) 
        DO UPDATE SET total_seconds = total_seconds + ?
    """, (user_id, guild_id, seconds, seconds))
    conn.commit()

def get_voice_stats(user_id: int, guild_id: int) -> int:
    cursor.execute("SELECT total_seconds FROM voice_stats WHERE user_id = ? AND guild_id = ?", (user_id, guild_id))
    result = cursor.fetchone()
    return result[0] if result else 0

def format_time(seconds: int) -> str:
    days = seconds // 86400
    hours = (seconds % 86400) // 3600
    minutes = (seconds % 3600) // 60
    secs = seconds % 60
    
    if days > 0:
        return f"{days}д {hours}ч {minutes}м"
    elif hours > 0:
        return f"{hours}ч {minutes}м {secs}с"
    elif minutes > 0:
        return f"{minutes}м {secs}с"
    else:
        return f"{secs}с"

def has_mod_role(member: discord.Member) -> bool:
    user_role_ids = [role.id for role in member.roles]
    return any(role_id in user_role_ids for role_id in MOD_ROLE_IDS)


# ============= ТИКЕТ-СИСТЕМА =============
class TicketModal(Modal):
    def __init__(self):
        super().__init__(title="📩 Создание тикета")
        self.question = TextInput(
            label="Ваш вопрос / проблема",
            style=discord.TextStyle.long,
            placeholder="Опишите подробно...",
            required=True,
            max_length=1500
        )
        self.add_item(self.question)

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        guild = interaction.guild
        member = interaction.user

        for channel in guild.channels:
            if channel.category_id == CATEGORY_ID and f"ticket-{member.id}" in channel.name:
                await interaction.followup.send("❌ У вас уже есть открытый тикет!", ephemeral=True)
                return

        overwrites = {
            guild.default_role: discord.PermissionOverwrite(read_messages=False),
            member: discord.PermissionOverwrite(read_messages=True, send_messages=True, attach_files=True)
        }
        
        for role_id in MOD_ROLE_IDS:
            role = guild.get_role(role_id)
            if role:
                overwrites[role] = discord.PermissionOverwrite(read_messages=True, send_messages=True)

        category = guild.get_channel(CATEGORY_ID)
        ticket_channel = await guild.create_text_channel(
            f"ticket-{member.name}-{member.id}",
            category=category,
            overwrites=overwrites
        )

        mod_mentions = " ".join([guild.get_role(rid).mention for rid in MOD_ROLE_IDS if guild.get_role(rid)])

        embed = discord.Embed(
            title="🎫 Тикет создан",
            description=f"**От:** {member.mention}\n\n**Вопрос:**\n{self.question.value}",
            color=discord.Color.blue()
        )

        view = CloseTicketView()
        await ticket_channel.send(f"{mod_mentions}", embed=embed, view=view)

        log_channel = guild.get_channel(LOG_CHANNEL_ID)
        if log_channel:
            log_embed = discord.Embed(
                title="📬 Новый тикет",
                description=f"**Пользователь:** {member.mention}\n**Канал:** {ticket_channel.mention}\n**Вопрос:**\n{self.question.value}",
                color=discord.Color.green()
            )
            await log_channel.send(embed=log_embed)

        await interaction.followup.send(f"✅ Тикет создан: {ticket_channel.mention}", ephemeral=True)


class CreateTicketButton(Button):
    def __init__(self):
        super().__init__(label="📩 Создать тикет", style=discord.ButtonStyle.primary, custom_id="create_ticket_btn")

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.send_modal(TicketModal())


class CloseTicketView(View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="🔒 Закрыть тикет", style=discord.ButtonStyle.danger, custom_id="close_ticket_btn")
    async def close_ticket(self, interaction: discord.Interaction, button: Button):
        if not has_mod_role(interaction.user):
            await interaction.response.send_message("❌ У вас нет прав закрывать тикет!", ephemeral=True)
            return

        channel = interaction.channel
        guild = interaction.guild
        
        await interaction.response.send_message("✅ Тикет будет закрыт через 3 секунды...", ephemeral=True)
        
        embed = discord.Embed(
            title="🔒 Тикет закрыт",
            description=f"Закрыл: {interaction.user.mention}",
            color=discord.Color.red()
        )
        await channel.send(embed=embed)
        
        await asyncio.sleep(3)
        
        log_channel = guild.get_channel(LOG_CHANNEL_ID)
        if log_channel:
            log_embed = discord.Embed(
                title="🔒 Тикет закрыт",
                description=f"**Канал:** {channel.name}\n**Закрыл:** {interaction.user.mention}",
                color=discord.Color.red()
            )
            await log_channel.send(embed=log_embed)
        
        await channel.delete(reason=f"Тикет закрыт {interaction.user}")


# ============= СИСТЕМА ЗАЯВОК НА РОЛИ =============
AVAILABLE_ROLES = {
    "admin": {
        "name": "👑 Администратор",
        "role_id": 123456789012345678,
        "description": "Полное управление сервером"
    },
    "moder": {
        "name": "🛡️ Модератор",
        "role_id": 123456789012345679,
        "description": "Следит за порядком"
    },
    "helper": {
        "name": "🤝 Хелпер",
        "role_id": 123456789012345680,
        "description": "Помогает новичкам"
    },
    "event": {
        "name": "🎉 Ивент-менеджер",
        "role_id": 123456789012345681,
        "description": "Проводит мероприятия"
    },
    "designer": {
        "name": "🎨 Дизайнер",
        "role_id": 123456789012345682,
        "description": "Создаёт визуал"
    },
    "music": {
        "name": "🎵 Музыкант",
        "role_id": 123456789012345683,
        "description": "Отвечает за музыку"
    },
}

user_temp_data = {}

class RoleRequestModal(Modal):
    def __init__(self, role_key: str):
        super().__init__(title=f"📝 Заявка на роль: {AVAILABLE_ROLES[role_key]['name']}")
        self.role_key = role_key
        
        self.nickname = TextInput(
            label="🎮 Ваш игровой никнейм",
            style=discord.TextStyle.short,
            placeholder="Введите ваш ник в игре...",
            required=True,
            max_length=50
        )
        self.add_item(self.nickname)
        
        self.server = TextInput(
            label="🌍 Сервер / Клан",
            style=discord.TextStyle.short,
            placeholder="Укажите сервер или клан...",
            required=True,
            max_length=100
        )
        self.add_item(self.server)

    async def on_submit(self, interaction: discord.Interaction):
        user_temp_data[interaction.user.id] = {
            "role_key": self.role_key,
            "role_name": AVAILABLE_ROLES[self.role_key]["name"],
            "nickname": self.nickname.value,
            "server": self.server.value,
            "step": "waiting_for_proof"
        }
        
        embed = discord.Embed(
            title="📎 **ПРИКРЕПИТЕ ДОКАЗАТЕЛЬСТВА**",
            description="━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
                        "**Теперь прикрепите фотографию/скриншот**\n"
                        "в качестве доказательств.\n\n"
                        "Просто отправьте фото в этот чат!\n\n"
                        "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━",
            color=discord.Color.blue()
        )
        
        await interaction.response.send_message(embed=embed, ephemeral=True)


class RoleSelect(discord.ui.Select):
    def __init__(self):
        options = []
        for key, role in AVAILABLE_ROLES.items():
            options.append(
                discord.SelectOption(
                    label=role["name"],
                    value=key,
                    description=role["description"][:100],
                    emoji=role["name"][0]
                )
            )
        
        super().__init__(
            placeholder="🎭 Выберите должность...",
            min_values=1,
            max_values=1,
            options=options
        )

    async def callback(self, interaction: discord.Interaction):
        role_key = self.values[0]
        modal = RoleRequestModal(role_key)
        await interaction.response.send_modal(modal)


class RoleRequestView(View):
    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(RoleSelect())


class ModerationView(View):
    def __init__(self, request_id: str, user_id: int, role_id: int, nickname: str, server: str, proof_url: str):
        super().__init__(timeout=None)
        self.request_id = request_id
        self.user_id = user_id
        self.role_id = role_id
        self.nickname = nickname
        self.server = server
        self.proof_url = proof_url

    @discord.ui.button(label="✅ Одобрить", style=discord.ButtonStyle.success, custom_id="approve_request")
    async def approve_button(self, interaction: discord.Interaction, button: Button):
        if not has_mod_role(interaction.user):
            await interaction.response.send_message("❌ У вас нет прав модератора!", ephemeral=True)
            return
        
        guild = interaction.guild
        member = guild.get_member(self.user_id)
        role = guild.get_role(self.role_id)
        
        if not member:
            await interaction.response.send_message("❌ Пользователь не найден на сервере!", ephemeral=True)
            return
        
        if not role:
            await interaction.response.send_message("❌ Роль не найдена!", ephemeral=True)
            return
        
        await member.add_roles(role)
        
        try:
            user_embed = discord.Embed(
                title="✅ ЗАЯВКА ОДОБРЕНА",
                description=f"Поздравляем! Вам выдана роль **{role.name}**\n\nМодератор: {interaction.user.mention}",
                color=discord.Color.green()
            )
            await member.send(embed=user_embed)
        except:
            pass
        
        embed = interaction.message.embeds[0]
        embed.color = discord.Color.green()
        embed.set_footer(text=f"✅ Одобрено {interaction.user.name} | {datetime.now().strftime('%d.%m.%Y %H:%M')}")
        
        await interaction.message.edit(embed=embed, view=None)
        await interaction.response.send_message("✅ Заявка одобрена! Роль выдана.", ephemeral=True)

    @discord.ui.button(label="❌ Отказать", style=discord.ButtonStyle.danger, custom_id="deny_request")
    async def deny_button(self, interaction: discord.Interaction, button: Button):
        if not has_mod_role(interaction.user):
            await interaction.response.send_message("❌ У вас нет прав модератора!", ephemeral=True)
            return
        
        modal = DenyReasonModal(self.request_id, self.user_id)
        await interaction.response.send_modal(modal)


class DenyReasonModal(Modal):
    def __init__(self, request_id: str, user_id: int):
        super().__init__(title="❌ Причина отказа")
        self.request_id = request_id
        self.user_id = user_id
        
        self.reason = TextInput(
            label="Причина отказа",
            style=discord.TextStyle.long,
            placeholder="Укажите причину, по которой заявка отклоняется...",
            required=True,
            max_length=500
        )
        self.add_item(self.reason)

    async def on_submit(self, interaction: discord.Interaction):
        guild = interaction.guild
        member = guild.get_member(self.user_id)
        
        if member:
            try:
                user_embed = discord.Embed(
                    title="❌ ЗАЯВКА ОТКЛОНЕНА",
                    description=f"**Причина:** {self.reason.value}\n\nМодератор: {interaction.user.mention}",
                    color=discord.Color.red()
                )
                await member.send(embed=user_embed)
            except:
                pass
        
        embed = interaction.message.embeds[0]
        embed.color = discord.Color.red()
        embed.add_field(name="❌ Причина отказа", value=f"```{self.reason.value}```", inline=False)
        embed.set_footer(text=f"❌ Отклонено {interaction.user.name} | {datetime.now().strftime('%d.%m.%Y %H:%M')}")
        
        await interaction.message.edit(embed=embed, view=None)
        await interaction.response.send_message("❌ Заявка отклонена. Пользователь уведомлён.", ephemeral=True)


# ============= ЛОГИ СЕРВЕРА =============

# 1. Логи выдачи и снятия ролей
@bot.event
async def on_member_update(before: discord.Member, after: discord.Member):
    log_channel = after.guild.get_channel(LOG_MODERATION_CHANNEL_ID)
    if not log_channel:
        return
    
    added_roles = [role for role in after.roles if role not in before.roles]
    for role in added_roles:
        embed = discord.Embed(
            title="📗 **ВЫДАЧА РОЛИ**",
            description=f"**Пользователь:** {after.mention}\n**Роль:** {role.mention}\n**ID:** {after.id}",
            color=discord.Color.green(),
            timestamp=datetime.now()
        )
        await log_channel.send(embed=embed)
    
    removed_roles = [role for role in before.roles if role not in after.roles]
    for role in removed_roles:
        embed = discord.Embed(
            title="📕 **СНЯТИЕ РОЛИ**",
            description=f"**Пользователь:** {after.mention}\n**Роль:** {role.mention}\n**ID:** {after.id}",
            color=discord.Color.red(),
            timestamp=datetime.now()
        )
        await log_channel.send(embed=embed)


# 2. Логи входа и выхода с сервера
@bot.event
async def on_member_join(member: discord.Member):
    log_channel = member.guild.get_channel(LOG_MEMBERS_CHANNEL_ID)
    if not log_channel:
        return
    
    embed = discord.Embed(
        title="✅ **ПОЛЬЗОВАТЕЛЬ ЗАШЁЛ**",
        description=f"**Пользователь:** {member.mention}\n**Имя:** {member.name}\n**ID:** {member.id}\n**Аккаунт создан:** {member.created_at.strftime('%d.%m.%Y %H:%M')}",
        color=discord.Color.green(),
        timestamp=datetime.now()
    )
    embed.set_thumbnail(url=member.avatar.url if member.avatar else member.default_avatar.url)
    await log_channel.send(embed=embed)


@bot.event
async def on_member_remove(member: discord.Member):
    log_channel = member.guild.get_channel(LOG_MEMBERS_CHANNEL_ID)
    if not log_channel:
        return
    
    embed = discord.Embed(
        title="❌ **ПОЛЬЗОВАТЕЛЬ ВЫШЕЛ**",
        description=f"**Пользователь:** {member.mention}\n**Имя:** {member.name}\n**ID:** {member.id}",
        color=discord.Color.red(),
        timestamp=datetime.now()
    )
    embed.set_thumbnail(url=member.avatar.url if member.avatar else member.default_avatar.url)
    await log_channel.send(embed=embed)


# 3. Логи удалённых и отредактированных сообщений
@bot.event
async def on_message_delete(message: discord.Message):
    if message.author.bot:
        return
    
    log_channel = message.guild.get_channel(LOG_MESSAGES_CHANNEL_ID)
    if not log_channel:
        return
    
    embed = discord.Embed(
        title="🗑️ **СООБЩЕНИЕ УДАЛЕНО**",
        description=f"**Канал:** {message.channel.mention}\n**Автор:** {message.author.mention}\n**ID:** {message.author.id}",
        color=discord.Color.dark_red(),
        timestamp=datetime.now()
    )
    
    if message.content:
        embed.add_field(name="📝 Текст сообщения:", value=f"```{message.content[:500]}```", inline=False)
    
    if message.attachments:
        embed.add_field(name="📎 Вложения:", value=f"Количество: {len(message.attachments)}", inline=False)
    
    await log_channel.send(embed=embed)


@bot.event
async def on_message_edit(before: discord.Message, after: discord.Message):
    if before.author.bot:
        return
    
    if before.content == after.content:
        return
    
    log_channel = before.guild.get_channel(LOG_MESSAGES_CHANNEL_ID)
    if not log_channel:
        return
    
    embed = discord.Embed(
        title="✏️ **СООБЩЕНИЕ ИЗМЕНЕНО**",
        description=f"**Канал:** {before.channel.mention}\n**Автор:** {before.author.mention}\n**ID:** {before.author.id}\n**[Перейти к сообщению]({after.jump_url})**",
        color=discord.Color.orange(),
        timestamp=datetime.now()
    )
    
    embed.add_field(name="📝 Было:", value=f"```{before.content[:500]}```", inline=False)
    embed.add_field(name="📝 Стало:", value=f"```{after.content[:500]}```", inline=False)
    
    await log_channel.send(embed=embed)


# 4. Логи голосовой активности + /voicestats
@bot.event
async def on_voice_state_update(member: discord.Member, before: discord.VoiceState, after: discord.VoiceState):
    # ===== СТАТИСТИКА ДЛЯ /voicestats =====
    if before.channel is None and after.channel is not None:
        voice_sessions[member.id] = datetime.now()
    elif before.channel is not None and after.channel is None:
        if member.id in voice_sessions:
            join_time = voice_sessions.pop(member.id)
            elapsed = int((datetime.now() - join_time).total_seconds())
            if elapsed > 0:
                add_voice_time(member.id, member.guild.id, elapsed)
    elif before.channel is not None and after.channel is not None and before.channel != after.channel:
        if member.id in voice_sessions:
            join_time = voice_sessions.pop(member.id)
            elapsed = int((datetime.now() - join_time).total_seconds())
            if elapsed > 0:
                add_voice_time(member.id, member.guild.id, elapsed)
        voice_sessions[member.id] = datetime.now()
    
    # ===== ЛОГИ ГОЛОСОВОЙ АКТИВНОСТИ =====
    log_channel = member.guild.get_channel(LOG_VOICE_CHANNEL_ID)
    if not log_channel:
        return
    
    # Заход в голосовой канал
    if before.channel is None and after.channel is not None:
        embed = discord.Embed(
            title="🔊 **ЗАШЁЛ В ГОЛОСОВОЙ КАНАЛ**",
            description=f"**Пользователь:** {member.mention}\n**Канал:** {after.channel.mention}\n**ID:** {member.id}",
            color=discord.Color.green(),
            timestamp=datetime.now()
        )
        await log_channel.send(embed=embed)
    
    # Выход из голосового канала
    elif before.channel is not None and after.channel is None:
        embed = discord.Embed(
            title="🔇 **ВЫШЕЛ ИЗ ГОЛОСОВОГО КАНАЛА**",
            description=f"**Пользователь:** {member.mention}\n**Канал был:** {before.channel.mention}\n**ID:** {member.id}",
            color=discord.Color.red(),
            timestamp=datetime.now()
        )
        await log_channel.send(embed=embed)
    
    # Перемещение между каналами
    elif before.channel is not None and after.channel is not None and before.channel != after.channel:
        embed = discord.Embed(
            title="🔄 **ПЕРЕМЕСТИЛСЯ В ДРУГОЙ КАНАЛ**",
            description=f"**Пользователь:** {member.mention}\n**Из:** {before.channel.mention}\n**В:** {after.channel.mention}\n**ID:** {member.id}",
            color=discord.Color.blue(),
            timestamp=datetime.now()
        )
        await log_channel.send(embed=embed)
    
    # Отключение/включение микрофона
    if before.self_mute != after.self_mute:
        status = "🔴 **ОТКЛЮЧИЛ МИКРОФОН**" if after.self_mute else "🟢 **ВКЛЮЧИЛ МИКРОФОН**"
        embed = discord.Embed(
            title=status,
            description=f"**Пользователь:** {member.mention}\n**В канале:** {after.channel.mention if after.channel else before.channel.mention}\n**ID:** {member.id}",
            color=discord.Color.orange() if after.self_mute else discord.Color.green(),
            timestamp=datetime.now()
        )
        await log_channel.send(embed=embed)
    
    # Отключение/включение звука
    if before.self_deaf != after.self_deaf:
        status = "🔇 **ОТКЛЮЧИЛ ЗВУК**" if after.self_deaf else "🔊 **ВКЛЮЧИЛ ЗВУК**"
        embed = discord.Embed(
            title=status,
            description=f"**Пользователь:** {member.mention}\n**В канале:** {after.channel.mention if after.channel else before.channel.mention}\n**ID:** {member.id}",
            color=discord.Color.red() if after.self_deaf else discord.Color.green(),
            timestamp=datetime.now()
        )
        await log_channel.send(embed=embed)


# 5. Логи банов и киков
@bot.event
async def on_member_ban(guild: discord.Guild, user: discord.User):
    log_channel = guild.get_channel(LOG_MODERATION_CHANNEL_ID)
    if not log_channel:
        return
    
    embed = discord.Embed(
        title="🔨 **ПОЛЬЗОВАТЕЛЬ ЗАБАНЕН**",
        description=f"**Пользователь:** {user.mention}\n**Имя:** {user.name}\n**ID:** {user.id}",
        color=discord.Color.dark_red(),
        timestamp=datetime.now()
    )
    await log_channel.send(embed=embed)


@bot.event
async def on_member_unban(guild: discord.Guild, user: discord.User):
    log_channel = guild.get_channel(LOG_MODERATION_CHANNEL_ID)
    if not log_channel:
        return
    
    embed = discord.Embed(
        title="✅ **ПОЛЬЗОВАТЕЛЬ РАЗБАНЕН**",
        description=f"**Пользователь:** {user.mention}\n**Имя:** {user.name}\n**ID:** {user.id}",
        color=discord.Color.green(),
        timestamp=datetime.now()
    )
    await log_channel.send(embed=embed)


# ============= ОБРАБОТЧИК ФОТО ДЛЯ ЗАЯВОК =============
@bot.event
async def on_message(message: discord.Message):
    if message.author.bot:
        await bot.process_commands(message)
        return
    
    if message.author.id in user_temp_data and user_temp_data[message.author.id]["step"] == "waiting_for_proof":
        if not message.attachments:
            await message.reply("❌ Пожалуйста, прикрепите **фотографию/скриншот** в качестве доказательства!", delete_after=10)
            await bot.process_commands(message)
            return
        
        attachment = message.attachments[0]
        proof_url = attachment.url
        data = user_temp_data.pop(message.author.id)
        
        request_id = str(uuid.uuid4())[:8]
        
        mod_channel = message.guild.get_channel(MOD_REQUESTS_CHANNEL_ID)
        if not mod_channel:
            await message.reply("❌ Канал для заявок не найден! Сообщите администратору.")
            await bot.process_commands(message)
            return
        
        embed = discord.Embed(
            title="📋 **НОВАЯ ЗАЯВКА НА РОЛЬ**",
            description=f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━",
            color=discord.Color.orange(),
            timestamp=datetime.now()
        )
        
        embed.add_field(name="👤 Пользователь", value=f"{message.author.mention}\n`{message.author.name}`", inline=True)
        embed.add_field(name="🎭 Запрашиваемая роль", value=data["role_name"], inline=True)
        embed.add_field(name="🆔 ID заявки", value=f"`{request_id}`", inline=True)
        embed.add_field(name="🎮 Игровой никнейм", value=f"```{data['nickname']}```", inline=False)
        embed.add_field(name="🌍 Сервер / Клан", value=f"```{data['server']}```", inline=False)
        embed.add_field(name="📎 Доказательства", value=f"[📸 Нажмите для просмотра фото]({proof_url})", inline=False)
        embed.set_image(url=proof_url)
        embed.set_footer(text="Нажмите на кнопки ниже, чтобы принять или отклонить заявку")
        
        role_id = AVAILABLE_ROLES[data["role_key"]]["role_id"]
        view = ModerationView(request_id, message.author.id, role_id, data["nickname"], data["server"], proof_url)
        
        await mod_channel.send(embed=embed, view=view)
        
        confirm_embed = discord.Embed(
            title="✅ ЗАЯВКА ОТПРАВЛЕНА",
            description=f"Ваша заявка на роль **{data['role_name']}** отправлена модераторам.\nID заявки: `{request_id}`\n\nОжидайте решения. Мы свяжемся с вами в ЛС!",
            color=discord.Color.green()
        )
        await message.reply(embed=confirm_embed, delete_after=30)
        
        try:
            await message.delete()
        except:
            pass
        
        await bot.process_commands(message)
        return
    
    await bot.process_commands(message)


# ============= ВСЕ СЛЕШ-КОМАНДЫ =============

# 1. /ping
@bot.tree.command(name="ping", description="Проверить задержку бота")
async def slash_ping(interaction: discord.Interaction):
    latency = round(bot.latency * 1000)
    embed = discord.Embed(
        title="🏓 Понг!",
        description=f"Задержка бота: **{latency}мс**",
        color=discord.Color.green()
    )
    await interaction.response.send_message(embed=embed, ephemeral=True)

# 2. /avatar
@bot.tree.command(name="avatar", description="Показать аватар пользователя")
async def slash_avatar(interaction: discord.Interaction, user: discord.User = None):
    if user is None:
        user = interaction.user
    embed = discord.Embed(title=f"🖼️ Аватар {user.name}", color=discord.Color.blue())
    embed.set_image(url=user.avatar.url if user.avatar else user.default_avatar.url)
    await interaction.response.send_message(embed=embed, ephemeral=True)

# 3. /clear
@bot.tree.command(name="clear", description="Очистить сообщения в канале")
@discord.app_commands.default_permissions(manage_messages=True)
async def slash_clear(interaction: discord.Interaction, amount: int):
    if amount < 1 or amount > 100:
        await interaction.response.send_message("❌ Укажи число от 1 до 100", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    deleted = await interaction.channel.purge(limit=amount)
    await interaction.followup.send(f"✅ Удалено {len(deleted)} сообщений", ephemeral=True)

# 4. /mute
@bot.tree.command(name="mute", description="Выдать мут пользователю")
@discord.app_commands.default_permissions(moderate_members=True)
async def slash_mute(interaction: discord.Interaction, user: discord.Member, minutes: int, reason: str = "Не указана"):
    if minutes < 1 or minutes > 40320:
        await interaction.response.send_message("❌ Время от 1 минуты до 28 дней", ephemeral=True)
        return
    await user.timeout(timedelta(minutes=minutes), reason=reason)
    embed = discord.Embed(title="🔇 Пользователь замучен", description=f"**Пользователь:** {user.mention}\n**Время:** {minutes} минут\n**Причина:** {reason}", color=discord.Color.orange())
    await interaction.response.send_message(embed=embed, ephemeral=True)

# 5. /kick
@bot.tree.command(name="kick", description="Кикнуть пользователя с сервера")
@discord.app_commands.default_permissions(kick_members=True)
async def slash_kick(interaction: discord.Interaction, user: discord.Member, reason: str = "Не указана"):
    if user.guild_permissions.administrator:
        await interaction.response.send_message("❌ Нельзя кикнуть администратора!", ephemeral=True)
        return
    embed = discord.Embed(title="👢 Пользователь кикнут", description=f"**Пользователь:** {user.mention}\n**Причина:** {reason}", color=discord.Color.red())
    await interaction.response.send_message(embed=embed, ephemeral=True)
    await user.kick(reason=reason)

# 6. /ban
@bot.tree.command(name="ban", description="Выдать роль бана пользователю")
@discord.app_commands.default_permissions(ban_members=True)
async def slash_ban(interaction: discord.Interaction, user: discord.Member, days: int, reason: str = "Не указана"):
    if days < 1 or days > 30:
        await interaction.response.send_message("❌ Укажи срок от 1 до 30 дней", ephemeral=True)
        return
    ban_role = interaction.guild.get_role(BAN_ROLE_ID)
    if not ban_role:
        await interaction.response.send_message("❌ Роль бана не найдена! Настрой BAN_ROLE_ID", ephemeral=True)
        return
    await user.add_roles(ban_role, reason=reason)
    async def unban_after_delay():
        await asyncio.sleep(days * 24 * 3600)
        if ban_role in user.roles:
            await user.remove_roles(ban_role, reason="Срок бана истёк")
    asyncio.create_task(unban_after_delay())
    embed = discord.Embed(title="🔨 Пользователь забанен", description=f"**Пользователь:** {user.mention}\n**Срок:** {days} дней\n**Причина:** {reason}", color=discord.Color.dark_red())
    await interaction.response.send_message(embed=embed, ephemeral=True)

# 7. /unpunish
@bot.tree.command(name="unpunish", description="Снять наказание с пользователя")
@discord.app_commands.default_permissions(moderate_members=True)
async def slash_unpunish(interaction: discord.Interaction, user: discord.Member, reason: str = "Не указана"):
    if user.timed_out_until:
        await user.timeout(None, reason=reason)
    ban_role = interaction.guild.get_role(BAN_ROLE_ID)
    if ban_role and ban_role in user.roles:
        await user.remove_roles(ban_role, reason=reason)
    embed = discord.Embed(title="✅ Наказание снято", description=f"**Пользователь:** {user.mention}\n**Причина снятия:** {reason}", color=discord.Color.green())
    await interaction.response.send_message(embed=embed, ephemeral=True)

# 8. /voicestats
@bot.tree.command(name="voicestats", description="Показать статистику активности в голосовых каналах")
async def slash_voicestats(interaction: discord.Interaction, user: discord.Member = None):
    if user is None:
        user = interaction.user
    total_seconds = get_voice_stats(user.id, interaction.guild.id)
    formatted_time = format_time(total_seconds)
    cursor.execute("SELECT user_id, total_seconds FROM voice_stats WHERE guild_id = ? ORDER BY total_seconds DESC LIMIT 5", (interaction.guild.id,))
    top_users = cursor.fetchall()
    embed = discord.Embed(title="🎙️ **Статистика голосовой активности**", description="━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━", color=discord.Color.from_rgb(114, 137, 218))
    embed.add_field(name=f"📊 **{user.display_name}**", value=f"```yaml\nОбщее время:\n{formatted_time}```", inline=False)
    if top_users:
        top_list = ""
        for i, (uid, seconds) in enumerate(top_users[:5], 1):
            member = interaction.guild.get_member(uid)
            if member:
                medal = ["🥇", "🥈", "🥉", "📌", "📌"][i-1] if i <= 3 else "📌"
                top_list += f"{medal} **{member.display_name[:20]}** — `{format_time(seconds)}`\n"
        if top_list:
            embed.add_field(name="🏆 **Топ активных участников**", value=top_list, inline=False)
    embed.set_thumbnail(url=user.avatar.url if user.avatar else user.default_avatar.url)
    await interaction.response.send_message(embed=embed, ephemeral=True)

# 9. /setup_ticket
@bot.tree.command(name="setup_ticket", description="📩 Создать сообщение с кнопкой для тикетов")
@discord.app_commands.default_permissions(administrator=True)
async def setup_ticket(interaction: discord.Interaction):
    channel = interaction.guild.get_channel(TICKET_CREATOR_CHANNEL_ID)
    if not channel:
        channel = interaction.channel
    
    view = View(timeout=None)
    view.add_item(CreateTicketButton())
    
    embed = discord.Embed(
        title="🛎️ **СИСТЕМА ПОДДЕРЖКИ**",
        description="━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                    "**Добро пожаловать в службу поддержки!**\n\n"
                    "Нажми на кнопку ниже, чтобы создать обращение\n"
                    "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━",
        color=discord.Color.from_rgb(45, 45, 85)
    )
    
    embed.add_field(
        name="📌 **ЧТО МОЖНО УКАЗАТЬ?**",
        value="```yaml\n✓ Вопросы по серверу\n✓ Жалобы на участников\n✓ Технические проблемы\n✓ Предложения и идеи```",
        inline=False
    )
    
    embed.add_field(
        name="✨ **НАЖМИТЕ НА КНОПКУ НИЖЕ**",
        value="━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━",
        inline=False
    )
    
    await channel.send(embed=embed, view=view)
    await interaction.response.send_message(f"✅ Сообщение создано в {channel.mention}", ephemeral=True)

# 10. /role
@bot.tree.command(name="role", description="🎭 Запросить роль (заявка рассматривается модераторами)")
async def role_request(interaction: discord.Interaction):
    embed = discord.Embed(
        title="🎭 **ЗАЯВКА НА РОЛЬ**",
        description="━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                    "**Выберите должность, которую хотите получить:**\n\n"
                    "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━",
        color=discord.Color.purple()
    )
    
    role_list = ""
    for key, role in AVAILABLE_ROLES.items():
        role_list += f"• {role['name']} — {role['description']}\n"
    
    embed.add_field(name="📋 **Доступные должности:**", value=role_list, inline=False)
    embed.set_footer(text="После выбора роли заполните анкету и прикрепите фото")
    
    view = RoleRequestView()
    await interaction.response.send_message(embed=embed, view=view, ephemeral=True)


# ============= ЗАПУСК БОТА =============
@bot.event
async def on_ready():
    print(f"✅ Бот {bot.user} запущен!")
    
    bot.add_view(CloseTicketView())
    
    try:
        synced = await bot.tree.sync()
        print(f"📋 Синхронизировано {len(synced)} слеш-команд")
    except Exception as e:
        print(f"❌ Ошибка синхронизации: {e}")
    
    await bot.change_presence(activity=discord.Game(name="/setup_ticket | /role | /voicestats"))


# ЗАПУСК (вставь свой токен)
bot.run(os.getenv("TOKEN"))