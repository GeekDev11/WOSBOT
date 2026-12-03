"""Self-service minister bookings using the existing appointments table.

The current minister schedule has ONE active dated occurrence per minister type.
No legacy appointment is silently deleted or assigned a date.
"""
import asyncio
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from discord import app_commands
import discord
from discord.ext import commands, tasks
from .permission_handler import PermissionManager
from .pimp_my_bot import menu_timeout, confirm_timeout

DB = "db/svs.sqlite"
USERS_DB = "db/users.sqlite"
ALLIANCE_DB = "db/alliance.sqlite"
TYPES = ("Construction Day", "Research Day", "Troops Training Day")
UTC = timezone.utc


def connect():
    db = sqlite3.connect(DB, timeout=30)
    db.execute("PRAGMA busy_timeout=30000")
    db.execute("PRAGMA journal_mode=WAL")
    db.row_factory = sqlite3.Row
    return db


def migrate(db):
    db.execute("""CREATE TABLE IF NOT EXISTS minister_event_dates (
        appointment_type TEXT PRIMARY KEY,
        event_date TEXT NOT NULL,
        enabled INTEGER NOT NULL DEFAULT 0,
        updated_by INTEGER NOT NULL
    )""")
    db.execute("""CREATE TABLE IF NOT EXISTS minister_reminder_channels (
        guild_id INTEGER PRIMARY KEY,
        channel_id INTEGER NOT NULL
    )""")
    db.execute("""CREATE TABLE IF NOT EXISTS minister_player_approvals (
        fid INTEGER PRIMARY KEY,
        discord_id INTEGER NOT NULL,
        guild_id INTEGER NOT NULL,
        approved_by INTEGER NOT NULL,
        approved_at TEXT NOT NULL
    )""")
    db.execute("""CREATE TABLE IF NOT EXISTS minister_player_claims (
        fid INTEGER PRIMARY KEY,
        guild_id INTEGER NOT NULL,
        discord_id INTEGER NOT NULL,
        claimed_at TEXT NOT NULL,
        claim_source TEXT NOT NULL
    )""")
    db.execute("""CREATE TABLE IF NOT EXISTS minister_claim_audit (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        fid INTEGER NOT NULL,
        guild_id INTEGER NOT NULL,
        old_discord_id INTEGER,
        new_discord_id INTEGER NOT NULL,
        changed_by INTEGER NOT NULL,
        changed_at TEXT NOT NULL,
        reason TEXT NOT NULL
    )""")
    db.execute("""CREATE TABLE IF NOT EXISTS minister_booking_owners (
        fid INTEGER NOT NULL,
        appointment_type TEXT NOT NULL,
        discord_id INTEGER NOT NULL,
        PRIMARY KEY(fid,appointment_type)
    )""")
    db.execute("""CREATE TABLE IF NOT EXISTS minister_reminder_deliveries (
        appointment_type TEXT NOT NULL,
        event_date TEXT NOT NULL,
        fid INTEGER NOT NULL,
        booking_time TEXT NOT NULL,
        lead_minutes INTEGER NOT NULL,
        discord_id INTEGER NOT NULL,
        delivered_at TEXT NOT NULL,
        PRIMARY KEY(appointment_type,event_date,fid,booking_time,lead_minutes)
    )""")
    db.execute("""CREATE TABLE IF NOT EXISTS minister_account_overrides (
        fid INTEGER PRIMARY KEY, guild_id INTEGER NOT NULL,
        discord_id INTEGER, changed_by INTEGER NOT NULL, changed_at TEXT NOT NULL
    )""")
    db.execute("""CREATE TABLE IF NOT EXISTS minister_pending_links (
        fid INTEGER NOT NULL, guild_id INTEGER NOT NULL, discord_id INTEGER NOT NULL,
        requested_at TEXT NOT NULL, PRIMARY KEY(fid,guild_id,discord_id)
    )""")
    # Detect legacy double-booked slots before enabling new reservations.
    duplicate=db.execute("SELECT 1 FROM appointments GROUP BY appointment_type,time "
                         "HAVING COUNT(*)>1 LIMIT 1").fetchone()
    if not duplicate:
        db.execute("CREATE UNIQUE INDEX IF NOT EXISTS minister_unique_occupied_time "
                   "ON appointments(appointment_type,time)")
    db.commit()


def active_events(db):
    rows = db.execute(
        "SELECT appointment_type,event_date FROM minister_event_dates WHERE enabled=1"
    ).fetchall()
    return {r["appointment_type"]:r["event_date"] for r in rows}


def slots(mode=0):
    if mode==0:
        return [f"{hour:02d}:{minute:02d}" for hour in range(24) for minute in (0,30)]
    # Compatibility with MinisterSchedule.get_time_slots(1).
    return ["00:00"]+[f"{hour:02d}:{minute:02d}" for hour in range(24) for minute in (15,45)]


def configured_slots(db):
    try:
        row=db.execute("SELECT context_id FROM reference WHERE context='slot_mode'").fetchone()
        mode=int(row[0]) if row else 0
    except sqlite3.OperationalError:
        mode=0
    return slots(mode)


def is_minister_server(guild_id):
    """A designated minister server may manage rosters from multiple guilds."""
    try:
        with closing(connect()) as db:
            row=db.execute(
                "SELECT context_id FROM reference WHERE context='minister guild id'"
            ).fetchone()
        return row is not None and int(row["context_id"])==int(guild_id)
    except (sqlite3.OperationalError,TypeError,ValueError):
        return False


def roster_member(fid, guild_id):
    """Look up a pre-existing alliance roster member, never create one.

    The alliance must belong to the Discord server in which the booking
    command is used. A bare FID is not proof of game account ownership.
    """
    try:
        fid=int(fid)
        if fid<=0:
            return None
    except (TypeError, ValueError):
        return None
    with closing(sqlite3.connect(USERS_DB,timeout=30)) as users:
        row=users.execute(
            "SELECT fid,nickname,alliance,discord_id FROM users WHERE fid=?",
            (fid,)
        ).fetchone()
    if not row or row[2] is None:
        return None
    with closing(sqlite3.connect(ALLIANCE_DB,timeout=30)) as alliances:
        alliance=alliances.execute(
            "SELECT name,discord_server_id FROM alliance_list WHERE alliance_id=?",
            (int(row[2]),)
        ).fetchone()
    if not alliance:
        return None
    # The member's alliance server or the explicitly configured minister
    # server may present a self-service booking for this roster FID.
    if alliance[1]!=int(guild_id) and not is_minister_server(guild_id):
        return None
    return {"fid":int(row[0]),"name":str(row[1] or row[0]),
            "alliance_id":int(row[2]),"alliance_name":str(alliance[0] or row[2]),
            "linked_discord":int(row[3]) if row[3] is not None else None}


def verified_recipient(db, member, guild_id):
    """Resolve current identity, never a booking creator or stale booking owner."""
    fid=member["fid"]
    override=db.execute("SELECT guild_id,discord_id FROM minister_account_overrides WHERE fid=?",(fid,)).fetchone()
    if override:
        return int(override["discord_id"]) if override["discord_id"] is not None and int(override["guild_id"])==guild_id else None
    approved=db.execute("SELECT discord_id,guild_id FROM minister_player_approvals WHERE fid=?",(fid,)).fetchone()
    if approved and int(approved["guild_id"])==guild_id:
        return int(approved["discord_id"])
    if member["linked_discord"] is not None:
        return int(member["linked_discord"])
    claim=db.execute("SELECT discord_id,guild_id,claim_source FROM minister_player_claims WHERE fid=?",(fid,)).fetchone()
    if claim and int(claim["guild_id"])==guild_id and claim["claim_source"] in ("roster_link","admin_transfer","admin_verified"):
        return int(claim["discord_id"])
    return None


def check_claim(db, member, discord_id, guild_id):
    if verified_recipient(db,member,guild_id)!=discord_id:
        raise PermissionError("Link your player account and obtain administrator verification first.")


def request_link(fid,guild_id,discord_id):
    member=roster_member(fid,guild_id)
    if member is None:
        raise ValueError("Player ID not found in the registered alliance roster.")
    with closing(connect()) as db:
        migrate(db)
        db.execute("BEGIN IMMEDIATE")
        current=verified_recipient(db,member,guild_id)
        if current==discord_id:
            return True
        if current is not None:
            raise PermissionError("This player is linked to another Discord account.")
        db.execute("INSERT OR IGNORE INTO minister_pending_links VALUES(?,?,?,?)",
                   (fid,guild_id,discord_id,datetime.now(UTC).isoformat()))
        db.commit()
    return False


def manage_link(fid,guild_id,discord_id,admin_id):
    member=roster_member(fid,guild_id)
    if member is None:
        raise ValueError("Player not found in the registered alliance roster.")
    if not PermissionManager.can_access_alliance(admin_id,guild_id,member["alliance_id"]):
        raise PermissionError("You cannot manage this alliance.")
    with closing(connect()) as db:
        migrate(db)
        db.execute("BEGIN IMMEDIATE")
        old=verified_recipient(db,member,guild_id)
        db.execute("INSERT INTO minister_account_overrides VALUES(?,?,?,?,?) ON CONFLICT(fid) DO UPDATE SET guild_id=excluded.guild_id,discord_id=excluded.discord_id,changed_by=excluded.changed_by,changed_at=excluded.changed_at",
                   (fid,guild_id,discord_id,admin_id,datetime.now(UTC).isoformat()))
        db.execute("DELETE FROM minister_pending_links WHERE fid=?",(fid,))
        db.execute("DELETE FROM minister_player_claims WHERE fid=?",(fid,))
        db.execute("DELETE FROM minister_player_approvals WHERE fid=?",(fid,))
        db.execute("DELETE FROM minister_booking_owners WHERE fid=?",(fid,))
        db.execute("INSERT INTO minister_claim_audit (fid,guild_id,old_discord_id,new_discord_id,changed_by,changed_at,reason) VALUES(?,?,?,?,?,?,?)",
                   (fid,guild_id,old,discord_id or 0,admin_id,datetime.now(UTC).isoformat(),"Minister account linked" if discord_id else "Minister account unlinked"))
        db.commit()
    return old


def lookup_for_member(fid, guild_id, discord_id):
    member=roster_member(fid,guild_id)
    if member is None:
        raise ValueError("Player ID not found in this server's registered alliance roster.")
    with closing(connect()) as db:
        migrate(db)
        check_claim(db,member,discord_id,guild_id)
    return member


def known_player_ids(discord_id,guild_id):
    """Only previously associated characters; never list entire rosters."""
    with closing(connect()) as db:
        migrate(db)
        claimed={int(r["fid"]) for r in db.execute(
            "SELECT fid FROM minister_player_claims WHERE discord_id=? AND guild_id=?",
            (discord_id,guild_id)
        ).fetchall()}
    with closing(sqlite3.connect(USERS_DB,timeout=30)) as db:
        linked={int(r[0]) for r in db.execute(
            "SELECT fid FROM users WHERE discord_id=?",(discord_id,)
        ).fetchall()}
    with closing(connect()) as db:
        overrides={int(r[0]) for r in db.execute("SELECT fid FROM minister_account_overrides WHERE discord_id=? AND guild_id=?",(discord_id,guild_id))}
        approvals={int(r[0]) for r in db.execute("SELECT fid FROM minister_player_approvals WHERE discord_id=? AND guild_id=?",(discord_id,guild_id))}
    known=[]
    for fid in sorted(claimed|linked|overrides|approvals):
        member=roster_member(fid,guild_id)
        if member is None:
            continue
        try:
            with closing(connect()) as db:
                check_claim(db,member,discord_id,guild_id)
        except PermissionError:
            continue
        known.append(member)
    return known


def transfer_claim(fid, guild_id, new_discord_id, admin_id):
    """Explicit audited correction of an incorrectly claimed roster FID."""
    member=roster_member(fid,guild_id)
    if member is None:
        raise ValueError("Player does not belong to an alliance registered in this server.")
    if member["linked_discord"] not in (None,new_discord_id):
        raise PermissionError(
            "This roster record is linked to a different Discord account. "
            "Correct that existing link using the admin account tools first."
        )
    with closing(connect()) as db:
        migrate(db)
        db.execute("BEGIN IMMEDIATE")
        old=db.execute("SELECT discord_id FROM minister_player_claims WHERE fid=?",
                       (fid,)).fetchone()
        old_id=int(old["discord_id"]) if old else None
        if old_id is None:
            owner=db.execute("SELECT discord_id FROM minister_booking_owners "
                             "WHERE fid=? LIMIT 1",(fid,)).fetchone()
            old_id=int(owner["discord_id"]) if owner else None
        db.execute(
            "INSERT INTO minister_player_claims "
            "(fid,guild_id,discord_id,claimed_at,claim_source) VALUES(?,?,?,?,?) "
            "ON CONFLICT(fid) DO UPDATE SET guild_id=excluded.guild_id,"
            "discord_id=excluded.discord_id,claimed_at=excluded.claimed_at,"
            "claim_source=excluded.claim_source",
            (fid,guild_id,new_discord_id,datetime.now(UTC).isoformat(),"admin_transfer")
        )
        # A previous approval cannot block the reassigned legitimate owner.
        db.execute("DELETE FROM minister_player_approvals WHERE fid=?",(fid,))
        db.execute(
            "UPDATE minister_booking_owners SET discord_id=? WHERE fid=?",
            (new_discord_id,fid)
        )
        db.execute(
            "INSERT INTO minister_booking_owners(fid,appointment_type,discord_id) "
            "SELECT a.fid,a.appointment_type,? FROM appointments a WHERE a.fid=? "
            "AND NOT EXISTS(SELECT 1 FROM minister_booking_owners o WHERE "
            "o.fid=a.fid AND o.appointment_type=a.appointment_type)",
            (new_discord_id,fid)
        )
        db.execute(
            "INSERT INTO minister_claim_audit "
            "(fid,guild_id,old_discord_id,new_discord_id,changed_by,changed_at,reason) "
            "VALUES(?,?,?,?,?,?,?)",
            (fid,guild_id,old_id,new_discord_id,admin_id,
             datetime.now(UTC).isoformat(),"Administrator corrected minister FID claim")
        )
        db.commit()
    return old_id


def book_many(discord_id, guild_id, fid, selections):
    """All-or-nothing new booking or own-slot movement, shared legacy table."""
    if not selections or any(t not in TYPES for t in selections):
        raise ValueError("Invalid appointment selection.")
    member=roster_member(fid,guild_id)
    if member is None:
        raise ValueError("This player is no longer in an alliance registered to this Discord server.")
    alliance=member["alliance_id"]
    with closing(connect()) as db:
        migrate(db)
        db.execute("BEGIN IMMEDIATE")
        # Recheck identity under the same write lock used for all slots,
        # preventing two Discord accounts from claiming the FID concurrently.
        member=roster_member(fid,guild_id)
        if member is None:
            raise ValueError("Player ID no longer exists in this server's alliance roster.")
        check_claim(db,member,discord_id,guild_id)
        alliance=member["alliance_id"]
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='index' "
                          "AND name='minister_unique_occupied_time'").fetchone():
            raise ValueError("An admin must resolve existing duplicate slots before member booking.")
        events = active_events(db)
        valid_times=set(configured_slots(db))
        if any(t not in valid_times for t in selections.values()):
            raise ValueError("Selected time is not valid in the current scheduling mode.")
        if not db.execute("SELECT 1 FROM minister_reminder_channels WHERE guild_id=?",
                          (guild_id,)).fetchone():
            raise ValueError("An administrator must configure the member reminder channel first.")
        now = datetime.now(UTC)
        previous = {}
        # A player cannot hold two minister types at the same UTC date/time.
        existing=db.execute("SELECT appointment_type,time FROM appointments WHERE fid=?",
                            (fid,)).fetchall()
        for booked in existing:
            other=booked["appointment_type"]
            if other not in selections:
                for selected_type,selected_time in selections.items():
                    if (events.get(other)==events.get(selected_type)
                            and booked["time"]==selected_time):
                        raise ValueError("These appointments overlap on the same day.")
        for typ,time in selections.items():
            if typ not in events:
                raise ValueError(f"{typ} reservations are not open.")
            start = datetime.fromisoformat(events[typ]+"T"+time+"+00:00")
            # Both mandatory reminders must be schedulable before confirmation.
            if start <= now+timedelta(minutes=5):
                raise ValueError(f"{typ} requires booking more than 5 minutes before its start.")
            occupied = db.execute(
                "SELECT fid FROM appointments WHERE appointment_type=? AND time=? AND fid!=?",
                (typ,time,fid)
            ).fetchone()
            if occupied:
                raise ValueError(f"{typ} at {time} UTC has already been booked.")
            current = db.execute(
                "SELECT time FROM appointments WHERE fid=? AND appointment_type=?",
                (fid,typ)
            ).fetchone()
            previous[typ]=current["time"] if current else None
        for first,first_time in selections.items():
            for second,second_time in selections.items():
                if first<second and events[first]==events[second] and first_time==second_time:
                    raise ValueError("Two selected appointments overlap on the same day.")
        # Claim the FID only when the complete multi-booking transaction succeeds.
        db.execute(
            "INSERT OR IGNORE INTO minister_player_claims "
            "(fid,guild_id,discord_id,claimed_at,claim_source) VALUES(?,?,?,?,?)",
            (fid,guild_id,discord_id,datetime.now(UTC).isoformat(),
             "roster_link" if member["linked_discord"]==discord_id else "first_reservation")
        )
        for typ,time in selections.items():
            db.execute("DELETE FROM appointments WHERE fid=? AND appointment_type=?", (fid,typ))
            db.execute(
                "INSERT INTO appointments(fid,appointment_type,time,alliance) VALUES(?,?,?,?)",
                (fid,typ,time,alliance)
            )
            db.execute(
                "INSERT INTO minister_booking_owners(fid,appointment_type,discord_id) VALUES(?,?,?) "
                "ON CONFLICT(fid,appointment_type) DO UPDATE SET discord_id=excluded.discord_id",
                (fid,typ,discord_id)
            )
        db.commit()
    return previous


def snapshot_owner(fid, appointment_type):
    """Legacy admin booking hook. Reservations never establish identity."""
    return False


class TypePicker(discord.ui.Select):
    def __init__(self, types):
        super().__init__(placeholder="Choose 1, 2, or all 3 ministers", min_values=1,max_values=len(types),
                         options=[discord.SelectOption(label=t,value=t) for t in types])
    async def callback(self, interaction):
        view=self.view
        view.types=list(self.values)
        view.choices.clear()
        view.same_for_all=False
        view.index=0
        view.page=0
        view.render()
        await interaction.response.edit_message(embed=view.embed(),view=view)


class TimePicker(discord.ui.Select):
    def __init__(self, times):
        super().__init__(placeholder="Select your available UTC time",min_values=1,max_values=1,
                         options=[discord.SelectOption(label=t+" UTC",value=t) for t in times])
    async def callback(self, interaction):
        view=self.view
        typ=view.types[view.index]
        view.choices[typ]=self.values[0]
        if view.same_for_all and view.index==0:
            for other in view.types[1:]:
                view.choices[other]=self.values[0]
            view.index=len(view.types)
        else:
            view.index+=1
        view.page=0
        view.render()
        await interaction.response.edit_message(embed=view.embed(),view=view)


class BookingWizard(discord.ui.View):
    def __init__(self, user_id, guild_id, fid, bot):
        super().__init__(timeout=menu_timeout())
        self.user_id=user_id
        self.bot=bot
        self.guild_id=guild_id
        self.fid=fid
        self.types=[]
        self.index=0
        self.page=0
        self.choices={}
        self.same_for_all=False
        self.render()

    async def interaction_check(self, interaction):
        if interaction.user.id != self.user_id or interaction.guild_id != self.guild_id:
            await interaction.response.send_message("This menu belongs to another member.",ephemeral=True)
            return False
        return True

    def embed(self):
        with closing(connect()) as db:
            dates=active_events(db)
            existing=db.execute(
                "SELECT appointment_type,time FROM appointments WHERE fid=?",
                (self.fid,)
            ).fetchall()
        previously={row["appointment_type"]:row["time"] for row in existing}
        if not self.types:
            date_info="\n".join(f"• {t}: {day} UTC" for t,day in dates.items())
            description="Select your ministers.\n\n"+(date_info or "No reservations open.")
            if previously:
                description+="\n\n**Your current bookings:**\n"+"\n".join(
                    f"• {t}: {time} UTC" for t,time in previously.items()
                )
        elif self.index<len(self.types):
            typ=self.types[self.index]
            description=f"Choose a time for **{typ}** on {dates.get(typ,'unavailable')} UTC.\nPage {self.page+1}/{self.total_pages()}."
            if self.index==0 and len(self.types)>1:
                description+="\nUse the Same time for all toggle if preferred."
        else:
            description="**Review your choices**\n"+"\n".join(
                f"• {t}: {dates.get(t,'date missing')} at {v} UTC" for t,v in self.choices.items()
            )
        return discord.Embed(title="Minister Reservations",description=description,color=discord.Color.blurple())

    def total_pages(self):
        with closing(connect()) as db:
            return max(1,(len(configured_slots(db))+23)//24)

    def render(self):
        self.clear_items()
        if not self.types:
            back=discord.ui.Button(label="Back",style=discord.ButtonStyle.secondary,row=3)
            async def back_home(inter):
                cog=self.bot.get_cog("MinisterSelfService")
                known=await asyncio.to_thread(known_player_ids,self.user_id,self.guild_id)
                await inter.response.edit_message(content=None,embed=discord.Embed(title="Minister Appointments"),view=MinisterIDStart(cog,self.user_id,self.guild_id,known))
            back.callback=back_home
            self.add_item(back)
            with closing(connect()) as db:
                dates=active_events(db)
            types=[t for t in TYPES if t in dates and dates[t]>=datetime.now(UTC).date().isoformat()]
            if types:
                self.add_item(TypePicker(types))
            return
        if self.index<len(self.types):
            typ=self.types[self.index]
            with closing(connect()) as db:
                migrate(db)
                occupied={r["time"] for r in db.execute(
                    "SELECT time FROM appointments WHERE appointment_type=? AND fid!=?",
                    (typ,self.fid)).fetchall()}
            with closing(connect()) as db:
                all_times=configured_slots(db)
            with closing(connect()) as db:
                dates=active_events(db)
                relevant=self.types if self.same_for_all and self.index==0 else [typ]
                blocked={r["time"] for other in relevant for r in db.execute(
                    "SELECT time FROM appointments WHERE appointment_type=? AND fid!=?",
                    (other,self.fid)).fetchall()}
            def usable(t):
                if t in blocked or any(other not in dates for other in relevant):
                    return False
                if len({dates[other] for other in relevant})!=len(relevant):
                    return False
                return all(datetime.fromisoformat(dates[other]+"T"+t+"+00:00")>
                           datetime.now(UTC)+timedelta(minutes=5) for other in relevant)
            available=[t for t in all_times[self.page*24:(self.page+1)*24] if usable(t)]
            if available:
                self.add_item(TimePicker(available))
            prev=discord.ui.Button(label="Earlier",style=discord.ButtonStyle.secondary,disabled=self.page==0)
            nextbtn=discord.ui.Button(label="Later",style=discord.ButtonStyle.secondary,disabled=self.page>=self.total_pages()-1)
            async def earlier(inter):
                self.page=max(0,self.page-1);self.render()
                await inter.response.edit_message(embed=self.embed(),view=self)
            async def later(inter):
                self.page=min(self.page+1,self.total_pages()-1);self.render()
                await inter.response.edit_message(embed=self.embed(),view=self)
            prev.callback=earlier;nextbtn.callback=later
            self.add_item(prev);self.add_item(nextbtn)
            if self.index==0 and len(self.types)>1:
                same=discord.ui.Button(
                    label="Same time for all: "+("ON" if self.same_for_all else "OFF"),
                    style=discord.ButtonStyle.primary if self.same_for_all else discord.ButtonStyle.secondary)
                async def toggle(inter):
                    self.same_for_all=not self.same_for_all
                    self.render()
                    await inter.response.edit_message(embed=self.embed(),view=self)
                same.callback=toggle
                self.add_item(same)
        else:
            confirm=discord.ui.Button(label="Confirm",style=discord.ButtonStyle.success)
            async def submit(inter):
                if getattr(self,"_submitting",False):
                    return await inter.response.send_message("Reservation is being processed.",ephemeral=True)
                self._submitting=True
                confirm.disabled=True
                await inter.response.defer()
                try:
                    previous=await asyncio.to_thread(
                        book_many,self.user_id,self.guild_id,self.fid,dict(self.choices))
                except (ValueError,PermissionError,sqlite3.Error) as e:
                    self.render()
                    error_embed=self.embed()
                    error_embed.add_field(name="Could not reserve",value=str(e)[:1024],inline=False)
                    self._submitting=False
                    await inter.edit_original_response(content=None,embed=error_embed,view=self)
                    return
                schedule=self.bot.get_cog("MinisterSchedule")
                menu=self.bot.get_cog("MinisterMenu")
                for typ,new_time in self.choices.items():
                    try:
                        if schedule:
                            await schedule.log_change(
                                action_type="reschedule" if previous.get(typ) else "add",
                                user=inter.user,appointment_type=typ,fid=self.fid,
                                old_time=previous.get(typ),new_time=new_time)
                        if menu:
                            await menu.update_channel_message(typ)
                    except Exception:
                        import logging
                        logging.getLogger(__name__).exception(
                            "Minister booking committed but schedule/log update failed")
                self.clear_items()
                with closing(connect()) as db:
                    dates=active_events(db)
                recap="\n".join(
                    f"• **{t}**: {dates.get(t,'date unknown')} at {time} UTC"
                    for t,time in self.choices.items())
                self._submitting=False
                await inter.edit_original_response(
                    content="✅ **Reservations confirmed**\n"+recap+"\nYou will be tagged 5 minutes before and at each appointment.",
                    embed=None,view=self
                )
            confirm.callback=submit
            self.add_item(confirm)
        back=discord.ui.Button(label="Back",style=discord.ButtonStyle.secondary,row=3)
        async def go_back(inter):
            if self.index==0:
                self.types=[]
                self.choices.clear()
                self.same_for_all=False
            else:
                self.index=0 if self.same_for_all else self.index-1
                for typ in self.types[self.index:]:
                    self.choices.pop(typ,None)
            self.page=0
            self.render()
            await inter.response.edit_message(embed=self.embed(),view=self)
        back.callback=go_back
        self.add_item(back)


class MinisterIDModal(discord.ui.Modal, title="Find Your Alliance Character"):
    fid=discord.ui.TextInput(
        label="Player ID (FID)",placeholder="Enter your in-game player ID",
        min_length=1,max_length=20,required=True
    )

    def __init__(self, cog, user_id, guild_id):
        super().__init__()
        self.cog=cog
        self.user_id=user_id
        self.guild_id=guild_id

    async def on_submit(self, interaction):
        if interaction.user.id!=self.user_id or interaction.guild_id!=self.guild_id:
            await interaction.response.send_message("This form belongs to another member.",ephemeral=True)
            return
        try:
            fid=int(str(self.fid.value).strip())
        except ValueError:
            await interaction.response.send_message("Enter a numeric player ID.",ephemeral=True)
            return
        await self.cog.link_player(interaction,fid)


class MinisterIDStart(discord.ui.View):
    def __init__(self,cog,user_id,guild_id,known=None):
        super().__init__(timeout=menu_timeout())
        self.cog=cog
        self.user_id=user_id
        self.guild_id=guild_id
        self.known=known or []
        options=[
            discord.SelectOption(label="Reserve an Appointment",value="reserve"),
            discord.SelectOption(label="My Reservations",value="view"),
        ] if self.known else [discord.SelectOption(label="Verify Player ID",value="link")]
        select=discord.ui.Select(placeholder="Select an option",options=options)
        async def choose(inter):
            if select.values[0]=="link":
                known=await asyncio.to_thread(known_player_ids,user_id,guild_id)
                if known:
                    await inter.response.edit_message(embed=discord.Embed(title="Minister Appointments"),view=MinisterIDStart(cog,user_id,guild_id,known))
                else:
                    await inter.response.send_modal(MinisterIDModal(cog,user_id,guild_id))
                return
            known=await asyncio.to_thread(known_player_ids,user_id,guild_id)
            if not known:
                await inter.response.edit_message(embed=discord.Embed(title="Minister Appointments",description="Verify your player ID first."),view=MinisterIDStart(cog,user_id,guild_id))
                return
            action=select.values[0]
            if len(known)==1:
                await cog.open_verified(inter,known[0]["fid"],action)
                return
            picker=discord.ui.View(timeout=menu_timeout())
            characters=discord.ui.Select(placeholder="Choose your linked player",options=[
                discord.SelectOption(label=m["name"][:100],value=str(m["fid"])) for m in known[:25]])
            async def character_callback(choose_inter):
                if choose_inter.user.id!=user_id or choose_inter.guild_id!=guild_id:
                    return await choose_inter.response.send_message("This menu belongs to another member.",ephemeral=True)
                await cog.open_verified(choose_inter,int(characters.values[0]),action)
            characters.callback=character_callback
            picker.add_item(characters)
            await inter.response.edit_message(embed=discord.Embed(title="Choose your player"),view=picker)
        select.callback=choose
        self.add_item(select)

    async def interaction_check(self,interaction):
        if interaction.user.id==self.user_id and interaction.guild_id==self.guild_id:
            return True
        await interaction.response.send_message("This menu belongs to another member.",ephemeral=True)
        return False


class ConfirmMinisterCharacter(discord.ui.View):
    def __init__(self,cog,user_id,guild_id,member):
        super().__init__(timeout=confirm_timeout())
        self.cog=cog
        self.user_id=user_id
        self.guild_id=guild_id
        self.member=member

    async def interaction_check(self,interaction):
        if interaction.user.id!=self.user_id or interaction.guild_id!=self.guild_id:
            await interaction.response.send_message("This character selection belongs to another member.",ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Confirm",style=discord.ButtonStyle.success)
    async def proceed(self,interaction,button):
        try:
            # This is only a preflight check: booking commits identity
            # atomically with the selected minister slots.
            await asyncio.to_thread(
                lookup_for_member,self.member["fid"],self.guild_id,self.user_id
            )
        except (PermissionError,ValueError,sqlite3.Error) as err:
            await interaction.response.send_message(str(err),ephemeral=True)
            return
        wizard=BookingWizard(self.user_id,self.guild_id,self.member["fid"],self.cog.bot)
        await interaction.response.edit_message(content=None,embed=wizard.embed(),view=wizard)


class MinisterSelfService(commands.Cog):
    def __init__(self,bot):
        self.bot=bot
        with closing(connect()) as db: migrate(db)
        self.reminders.start()

    async def cog_unload(self):
        self.reminders.cancel()

    async def open_player(self,interaction,fid):
        try:
            member=await asyncio.to_thread(
                lookup_for_member,fid,interaction.guild_id,interaction.user.id
            )
        except (ValueError,PermissionError,sqlite3.Error) as err:
            await interaction.response.send_message(str(err),ephemeral=True)
            return
        description=(
            f"**{member['name']}**\n"
            f"Player ID: `{member['fid']}`\n"
            f"Alliance: **{member['alliance_name']}**"
        )
        embed=discord.Embed(
            title="Confirm Your Alliance Character",description=description,
            color=discord.Color.blurple()
        )
        view=ConfirmMinisterCharacter(self,interaction.user.id,interaction.guild_id,member)
        await interaction.response.send_message(embed=embed,view=view,ephemeral=True)

    async def link_player(self,interaction,fid):
        await interaction.response.defer(ephemeral=True,thinking=True)
        try:
            linked=await asyncio.to_thread(request_link,fid,interaction.guild_id,interaction.user.id)
            msg="Account already verified." if linked else "Verification requested. An administrator must approve your account."
        except (ValueError,PermissionError,sqlite3.Error) as err:
            msg=str(err)
        known=await asyncio.to_thread(known_player_ids,interaction.user.id,interaction.guild_id)
        await interaction.edit_original_response(content=None,embed=discord.Embed(title="Minister Appointments",description=msg),
            view=MinisterIDStart(self,interaction.user.id,interaction.guild_id,known))

    async def open_verified(self,interaction,fid,action):
        try:
            member=await asyncio.to_thread(lookup_for_member,fid,interaction.guild_id,interaction.user.id)
            if action=="view":
                with closing(connect()) as db:
                    rows=db.execute("SELECT a.appointment_type,a.time,e.event_date FROM appointments a JOIN minister_event_dates e ON e.appointment_type=a.appointment_type WHERE a.fid=?",(fid,)).fetchall()
                lines=[f"{r['appointment_type']}: {r['event_date']} at {r['time']} UTC" for r in rows if datetime.fromisoformat(r["event_date"]+"T"+r["time"]+"+00:00")>=datetime.now(UTC)]
                embed=discord.Embed(title="My Reservations",description="\n".join(lines) or "No upcoming reservations.")
                await interaction.response.edit_message(embed=embed,view=MinisterIDStart(self,interaction.user.id,interaction.guild_id,[member]))
                return
            wizard=BookingWizard(interaction.user.id,interaction.guild_id,fid,self.bot)
            await interaction.response.edit_message(embed=wizard.embed(),view=wizard)
        except (ValueError,PermissionError,sqlite3.Error) as err:
            await interaction.response.send_message(str(err),ephemeral=True)

    @app_commands.command(name="minister",description="Link your account or reserve a minister appointment")
    @app_commands.guild_only()
    async def minister(self,interaction:discord.Interaction):
        await interaction.response.defer(ephemeral=True,thinking=True)
        known=await asyncio.to_thread(known_player_ids,interaction.user.id,interaction.guild_id)
        embed=discord.Embed(title="Minister Appointments",description=None if known else "Verify your player ID once to access reservations.")
        await interaction.edit_original_response(embed=embed,view=MinisterIDStart(self,interaction.user.id,interaction.guild_id,known))

    async def minister_event_set(self,interaction:discord.Interaction,appointment_type:str,date_utc:str,enabled:bool):
        if not PermissionManager.is_global_admin(interaction.user.id,interaction.guild_id):
            await interaction.response.send_message("Global admin access required.",ephemeral=True);return
        try:
            date=datetime.strptime(date_utc,"%Y-%m-%d").date().isoformat()
        except ValueError:
            await interaction.response.send_message("Enter the date as YYYY-MM-DD.",ephemeral=True);return
        with closing(connect()) as db:
            migrate(db)
            existing=db.execute("SELECT event_date FROM minister_event_dates WHERE appointment_type=?",
                                (appointment_type,)).fetchone()
            if existing and existing["event_date"]!=date:
                booked=db.execute("SELECT COUNT(*) FROM appointments WHERE appointment_type=?",
                                  (appointment_type,)).fetchone()[0]
                if booked:
                    await interaction.response.send_message(
                        "Cannot change this event date with existing bookings. Archive and clear the old cycle first.",
                        ephemeral=True
                    )
                    return
            db.execute("INSERT INTO minister_event_dates(appointment_type,event_date,enabled,updated_by) "
                       "VALUES(?,?,?,?) ON CONFLICT(appointment_type) DO UPDATE SET "
                       "event_date=excluded.event_date,enabled=excluded.enabled,updated_by=excluded.updated_by",
                       (appointment_type,date,int(enabled),interaction.user.id))
            db.commit()
        await interaction.response.send_message(
            f"{appointment_type}: {date} UTC — {'open' if enabled else 'closed'}. Existing bookings remain intact.",
            ephemeral=True
        )

    async def minister_reminder_channel(self,interaction:discord.Interaction,channel:discord.TextChannel):
        if not PermissionManager.is_global_admin(interaction.user.id,interaction.guild_id):
            await interaction.response.send_message("Global admin access required.",ephemeral=True);return
        me=interaction.guild.me
        perms=channel.permissions_for(me)
        if not perms.send_messages:
            await interaction.response.send_message("Bot must be able to send in this channel.",ephemeral=True);return
        with closing(connect()) as db:
            migrate(db)
            db.execute("INSERT INTO minister_reminder_channels(guild_id,channel_id) VALUES(?,?) "
                       "ON CONFLICT(guild_id) DO UPDATE SET channel_id=excluded.channel_id",
                       (interaction.guild_id,channel.id))
            db.commit()
        await interaction.response.send_message(
            f"Personal minister reminders will mention members in {channel.mention}. "
            "Make sure your members can see this channel.",
            ephemeral=True
        )

    async def minister_approve(self,interaction:discord.Interaction,player_id:int):
        with closing(sqlite3.connect(USERS_DB,timeout=30)) as db:
            row=db.execute("SELECT discord_id,discord_server_id,alliance FROM users WHERE fid=?",
                           (player_id,)).fetchone()
        if not row or row[0] is None or row[1]!=interaction.guild_id:
            await interaction.response.send_message("Player must be linked in this server first.",ephemeral=True);return
        if not PermissionManager.can_access_alliance(interaction.user.id,interaction.guild_id,row[2]):
            await interaction.response.send_message("You cannot approve characters in this alliance.",ephemeral=True);return
        with closing(connect()) as db:
            migrate(db)
            db.execute("INSERT INTO minister_player_approvals(fid,discord_id,guild_id,approved_by,approved_at) "
                       "VALUES(?,?,?,?,?) ON CONFLICT(fid) DO UPDATE SET discord_id=excluded.discord_id,"
                       "guild_id=excluded.guild_id,approved_by=excluded.approved_by,approved_at=excluded.approved_at",
                       (player_id,row[0],interaction.guild_id,interaction.user.id,datetime.now(UTC).isoformat()))
            db.commit()
        # Approved owners of already-booked legacy appointments are also entitled
        # to personal reminders, without changing or removing their saved slots.
        with closing(connect()) as db:
            rows=db.execute("SELECT appointment_type FROM appointments WHERE fid=?",
                            (player_id,)).fetchall()
        for record in rows:
            snapshot_owner(player_id,record["appointment_type"])
        await interaction.response.send_message(
            f"Approved linked player {player_id} for minister booking and personal reminders.",
            ephemeral=True)

    async def minister_claim_transfer(
        self,interaction:discord.Interaction,player_id:int,member:discord.Member
    ):
        roster=await asyncio.to_thread(roster_member,player_id,interaction.guild_id)
        if roster is None:
            await interaction.response.send_message(
                "This FID is not in an alliance registered to this server.",ephemeral=True
            )
            return
        if not PermissionManager.can_access_alliance(
            interaction.user.id,interaction.guild_id,roster["alliance_id"]
        ):
            await interaction.response.send_message(
                "You cannot transfer claims for this alliance.",ephemeral=True
            )
            return
        try:
            previous=await asyncio.to_thread(
                transfer_claim,player_id,interaction.guild_id,member.id,interaction.user.id
            )
        except (ValueError,PermissionError,sqlite3.Error) as err:
            await interaction.response.send_message(str(err),ephemeral=True)
            return
        await interaction.response.send_message(
            f"Minister owner updated for FID `{player_id}` to {member.mention}. "
            f"Previous Discord owner: {f'<@{previous}>' if previous else 'none'}. "
            "Changes were saved in the minister claim audit.",
            ephemeral=True
        )

    @tasks.loop(seconds=30)
    async def reminders(self):
        now=datetime.now(UTC)
        pending=[]
        with closing(connect()) as db:
            migrate(db)
            for typ,day in db.execute("SELECT appointment_type,event_date FROM minister_event_dates"):
                rows=db.execute(
                    "SELECT a.fid,a.time FROM appointments a "
                    "WHERE a.appointment_type=?",(typ,)).fetchall()
                for r in rows:
                    start=datetime.fromisoformat(day+"T"+r["time"]+"+00:00")
                    for lead in (5,0):
                        due=start-timedelta(minutes=lead)
                        if not (due<=now<min(due+timedelta(minutes=2), start if lead else start+timedelta(minutes=2))):
                            continue
                        key=(typ,day,r["fid"],r["time"],lead)
                        if db.execute("SELECT 1 FROM minister_reminder_deliveries WHERE "
                                      "appointment_type=? AND event_date=? AND fid=? AND booking_time=? AND lead_minutes=?",
                                      key).fetchone():
                            continue
                        pending.append(key)
        for typ,day,fid,time,lead in pending:
            schedule=self.bot.get_cog("MinisterSchedule")
            if not schedule: continue
            guild=await schedule.get_log_guild(None)
            if guild is None: continue
            roster=roster_member(fid,guild.id)
            if roster is None: continue
            with closing(connect()) as db:
                row=db.execute("SELECT 1 FROM appointments WHERE fid=? AND appointment_type=? AND time=?",(fid,typ,time)).fetchone()
                user_id=verified_recipient(db,roster,guild.id)
                delivery=db.execute("SELECT channel_id FROM minister_reminder_channels WHERE guild_id=?",(guild.id,)).fetchone()
            if not row or not user_id or delivery is None: continue
            channel=guild.get_channel(delivery["channel_id"])
            if channel is None: continue
            member=guild.get_member(user_id)
            if member is None:
                try:
                    member=await guild.fetch_member(user_id)
                except discord.HTTPException:
                    continue
            if not channel.permissions_for(member).view_channel: continue
            # Recheck after network access to avoid notifying a revoked link.
            with closing(connect()) as db:
                if verified_recipient(db,roster_member(fid,guild.id) or roster,guild.id)!=user_id: continue
                if not db.execute("SELECT 1 FROM appointments WHERE fid=? AND appointment_type=? AND time=?",(fid,typ,time)).fetchone(): continue
            message=(f"<@{user_id}> Your **{typ}** minister appointment "
                     +("starts in **5 minutes**!" if lead==5 else "starts **now**!")
                     +f"\nDate: {day} · Time: {time} UTC")
            try:
                await channel.send(message,allowed_mentions=discord.AllowedMentions(users=True,roles=False,everyone=False))
            except (discord.HTTPException,discord.Forbidden):
                continue
            with closing(connect()) as db:
                db.execute("INSERT OR IGNORE INTO minister_reminder_deliveries VALUES(?,?,?,?,?,?,?)",
                           (typ,day,fid,time,lead,user_id,datetime.now(UTC).isoformat()))
                db.commit()

    @reminders.before_loop
    async def ready(self):
        await self.bot.wait_until_ready()


async def setup(bot):
    await bot.add_cog(MinisterSelfService(bot))
