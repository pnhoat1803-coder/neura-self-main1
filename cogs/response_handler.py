# This file is part of NeuraSelf-UwU.
# Copyright (c) 2025-Present Routo
#
# NeuraSelf-UwU is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# You should have received a copy of the GNU General Public License
# along with NeuraSelf-UwU. If not, see <https://www.gnu.org/licenses/>.


"""
Author: Routo
NeuraSelf-UwU - https://github.com/routo-loop/neura-self
"""




import discord
from discord.ext import commands
import asyncio
import hashlib
import re
import time
import random
import core.state as state
from utils import blackjack_agent

class ResponseHandler(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.last_success_time = {}
        # Dedup cache for OwO response logging: (msg_id, content_hash) -> bool
        self._logged_owo_msgs: dict[tuple, bool] = {}
        self._logged_owo_msgs_maxlen = 200
        self._last_cash_msg_id = None
        self._sent_rare_pet_msg_ids: dict[int, bool] = {}
        self._sent_rare_box_keys: dict[tuple, bool] = {}
        self._sent_daily_msg_ids: dict[int, bool] = {}
        self._last_daily_webhook_ts: float = 0.0
        self.success_triggers = {
            'hunt': ['you found:', 'you found', 'found:', 'is empowered by', 'caught a', 'caught an'],
            'battle': ['you won', 'you lost', 'goes into battle', 'battle!', 'won in', 'lost in', 'team gained', 'streak:', 'battle team gained', 'battle goes into', 'you won in', 'you lost in', 'wins!'],
            'curse': ['puts a curse on', 'is cursed', 'ghostly curse'],
            'pray': ['prays for', 'prays...'],
            'cookie': ['gave a cookie to', 'sent a cookie', 'got a cookie from'],
            'daily': ['collected your daily', 'daily reward'],
            'emote': [' hugs ', ' kisses ', ' slaps ', ' punches ', ' cuddles ', ' pats ', ' pokes ', ' bites ', ' blushes at ', ' stares at ', ' cries to ', ' pouts at '],
            'gamble': ['chose heads', 'chose tails', '___slots___', 'bet <:cowoncy:']
        }

    _CMD_ALIAS_MAP = {
        "h": "hunt",
        "hunt": "hunt",
        "b": "battle",
        "battle": "battle",
        "fight": "battle",
        "owo": "owo",
        "uwu": "owo",
    }

    def match_command_type(self, content: str) -> str | None:
        """Map spaced/unspaced command text (e.g. 'owo h', 'owoh', 'o h', 'oh', 'owob') to canonical command type."""
        token = state._extract_cmd_token(content)
        if not token:
            prefix = str(getattr(self.bot, "prefix", "") or "").lower().strip()
            cleaned = (content or "").lower().strip()
            if prefix and cleaned.startswith(prefix):
                rest = cleaned[len(prefix):].strip()
                token = rest.split()[0] if rest.split() else "owo"
        return self._CMD_ALIAS_MAP.get(token)

    @commands.Cog.listener()
    async def on_message(self, message):
        await self._process_response(message)

    @commands.Cog.listener()
    async def on_message_edit(self, before, after):
        await self._process_response(after)

    async def _process_response(self, message):
        if message.author.id == self.bot.user.id:
            content_clean = (message.content or "").lower().strip()
            cmd_type = self.match_command_type(content_clean)
            if cmd_type == "owo":
                self._track_quest_progress("Say 'owo'")
            return

        from core.defaults import get_advanced
        monitor_id = str(get_advanced(self.bot.config, 'monitor_bot_id', '408785106942164992'))
        if str(message.author.id) != monitor_id:
            return

        if self.bot.owo_user is None:
            self.bot.owo_user = message.author

        all_channels = [str(c) for c in self.bot.channels]
        if str(message.channel.id) not in all_channels:
            return

        full_content = self.bot.get_full_content(message)

        # --- OwO Response Logging ---
        if get_advanced(self.bot.config, "log_owo_responses", True):
            self._log_owo_response(message, full_content)

        await self._handle_blackjack(message)

        await self._handle_cooldowns(full_content, message)

        if "challenges you to a duel" in full_content and self.bot.user.mentioned_in(message):
            accepted_via_button = False
            if message.components:
                for row in message.components:
                    for comp in row.children:
                        if getattr(comp, 'custom_id', None) == 'battle_accept':
                            self.bot.log("INFO", "Accepting battle challenge via button click...")
                            accepted_via_button = await self.bot.interactions.click_button('battle_accept', message)
                            break
            if not accepted_via_button:
                self.bot.log("INFO", "Fallback: Accepting battle challenge via owo ab command...")
                await self.bot.neura_enqueue("owo ab", priority=4)

        await self._handle_battle_results(full_content, message)

        if self.bot.is_message_for_me(message) or any(t in full_content for t in self.success_triggers['emote']):
            xp_match = re.search(r'(?:\+|gained\s+)(\d+)\s*xp', full_content, re.IGNORECASE)
            if xp_match:
                xp_gained = int(xp_match.group(1))
                self._track_quest_progress("xp from", count=xp_gained)

            await self._handle_success(full_content, message)
            await self._handle_status_updates(full_content, message)
            await self._trigger_webhook_events(full_content, message)
        elif getattr(message, "guild", None) is None:
            await self._trigger_webhook_events(full_content, message)

    # ------------------------------------------------------------------
    # Webhook Event Detection & Triggers
    # ------------------------------------------------------------------
    
    @staticmethod
    def extract_webhook_text(message) -> str:
        """Full searchable text: content + embed title/description/fields/footer + flattened Components V2."""
        return ResponseHandler.build_owo_preview(message, max_len=8000)

    @staticmethod
    def extract_image_url(message) -> str:
        """First valid HTTP/HTTPS embed thumbnail or image URL (used for {animal_image_url})."""
        for em in (getattr(message, "embeds", None) or []):
            for attr in ("thumbnail", "image"):
                obj = getattr(em, attr, None)
                url = getattr(obj, "url", None) if obj else None
                if url and str(url).strip().startswith(("http://", "https://")):
                    return str(url).strip()
        return ""

    async def _trigger_webhook_events(self, full_content: str, message):
        """Detect and trigger real-time Neura-Self webhook events from OwO Bot responses."""
        try:
            text = self.extract_webhook_text(message) or full_content or ""
            await self._detect_rare_pet_webhook(text, message)
            await self._detect_rare_boxes_webhook(text, message)
            await self._detect_daily_webhook(text, message)
        except Exception as e:
            self.bot.log("WARN", f"[Webhook] Event detection error: {e}")

    # Rank classification for Neura-Self rare_pet (S, L, F, H, d, B)
    _RARE_RANK_PRIORITY = {"S": 6, "d": 5, "B": 4, "F": 3, "H": 2, "L": 1}
    _RANK_SHORTCODE_MAP = {
        "special": "S", "srank": "S", "rank_s": "S", "s_rank": "S",
        "legendary": "L", "lrank": "L", "rank_l": "L", "l_rank": "L",
        "fabled": "F", "frank": "F", "rank_f": "F", "f_rank": "F",
        "hidden": "H", "hrank": "H", "rank_h": "H", "h_rank": "H",
        "distorted": "d", "drank": "d", "rank_d": "d", "d_rank": "d",
        "bot": "B", "botrank": "B", "brank": "B", "rank_b": "B", "b_rank": "B",
    }
    _NON_PET_SHORTCODES = frozenset({
        "common", "uncommon", "rare", "epic", "mythical",
        "special", "srank", "rank_s", "s_rank",
        "legendary", "lrank", "rank_l", "l_rank",
        "fabled", "frank", "rank_f", "f_rank",
        "hidden", "hrank", "rank_h", "h_rank",
        "distorted", "drank", "rank_d", "d_rank",
        "bot", "botrank", "brank", "rank_b", "b_rank",
        "cowoncy", "blank", "gem", "lootbox", "crate", "fbox", "bcr", "wcr",
    })
    _RANK_WORD_SET = frozenset({
        "common", "uncommon", "rare", "epic", "mythical",
        "special", "legendary", "fabled", "hidden", "distorted", "bot",
    })

    # Matches "caught a <Name>", "caught an <Name>", etc.
    _CATCH_RE = re.compile(r"caught (?:an?|\d+)?\s*(?:\*\*)?([A-Za-z][A-Za-z '\-]{1,40}?)(?:\*\*)?(?=[\s.,!|\n]|$)", re.IGNORECASE)
    _EMOJI_CATCH_RE = re.compile(r"<a?:(\w+):\d+>")
    # Inventory / Zoo rejection patterns (4-layer guard against `owo inv` & `owo zoo` false-positives)
    _INVENTORY_HEADER_RE = re.compile(r"(?:^|[\s|])'s\s+(?:inventory|gems|zoo)(?:[\s|]|:|$)|\bzoo\s+points\b", re.IGNORECASE)
    _INVENTORY_ITEM_RE = re.compile(r"(?:^|[\s|])(?:Hgem\d+|Egem\d+|Lgem\d+|Sgem\d+|Mgem\d+|Blank)(?:[\s|:,]|$)", re.IGNORECASE)
    _INVENTORY_BALANCE_RE = re.compile(r"\*\*(?:cash|inventory|gems|balance|zoo)\*\*", re.IGNORECASE)
    # Hunt context phrases
    _HUNT_CONTEXT_RE = re.compile(r"hunt is empowered by|spent \d+ cowoncy and caught|caught an?\b|caught the following", re.IGNORECASE)
    # Gem token filter (discard Mgem3, Blank, etc. from animal list)
    _GEM_TOKEN_RE = re.compile(r"^(?:[HELSM]gem\d+|Blank)$", re.IGNORECASE)

    @staticmethod
    def _remember_dedup(cache: dict, key, maxlen: int = 200) -> bool:
        """Return True if ``key`` is new (and record it); False if already seen."""
        if key is None:
            return True
        if key in cache:
            return False
        cache[key] = True
        if len(cache) > maxlen:
            cache.pop(next(iter(cache)))
        return True

    def _extract_rare_pet_matches(self, text: str) -> list[tuple[str, str]]:
        """Extract ``[(rank_code, pet_name), ...]`` for ranks S, L, F, H, d, B from hunt text."""
        matches: list[tuple[str, str]] = []
        rank_token_re = re.compile(
            r"<a?:(?P<emoji>\w+):\d+>"
            r"|\[(?P<bracket>[SLFHdB])\]"
            r"|\b(?P<word>special|legendary|fabled|hidden|distorted)\b"
            r"|(?:caught\s+(?:an?\s+)?|found\s+(?:an?\s+)?|rank\s*:\s*|dòng\s+)(?:\*\*)?(?P<botword>bot)\b",
            re.IGNORECASE,
        )

        # Fallback animal names extracted across message (excluding rank/gem/system tokens)
        fallback_animals: list[str] = []
        for m in self._CATCH_RE.finditer(text):
            cand = m.group(1).strip(" *")
            if (
                cand
                and cand.lower() not in ("a", "an", "you", "your", "the", "following")
                and cand.lower() not in self._RANK_WORD_SET
                and not self._GEM_TOKEN_RE.match(cand)
            ):
                fallback_animals.append(cand.title())
        for code in self._EMOJI_CATCH_RE.findall(text):
            low_code = code.lower()
            if low_code not in self._NON_PET_SHORTCODES and not self._GEM_TOKEN_RE.match(code):
                name = code.replace("_", " ").title()
                if name.lower() not in [a.lower() for a in fallback_animals]:
                    fallback_animals.append(name)

        for rm in rank_token_re.finditer(text):
            rank_code = ""
            if rm.group("emoji"):
                rank_code = self._RANK_SHORTCODE_MAP.get(rm.group("emoji").lower(), "")
            elif rm.group("bracket"):
                raw_b = rm.group("bracket")
                rank_code = "d" if raw_b.lower() == "d" else raw_b.upper()
            elif rm.group("word"):
                rank_code = self._RANK_SHORTCODE_MAP.get(rm.group("word").lower(), "")
            elif rm.group("botword"):
                rank_code = "B"
            if not rank_code:
                continue

            tail = text[rm.end(): rm.end() + 80]
            # Bound search to the current segment before comma/newline/period/exclamation
            seg = re.split(r"[,\n!|.]", tail, maxsplit=1)[0]
            pet_name = ""

            # 1) Bolded name immediately after rank token (skipping optional emoji)
            bold_m = re.search(r"\*\*([A-Za-z][A-Za-z '\-]{1,40}?)\*\*", seg)
            if bold_m:
                cand = bold_m.group(1).strip(" *")
                if cand.lower() not in self._RANK_WORD_SET and not self._GEM_TOKEN_RE.match(cand):
                    pet_name = cand.title()

            # 2) Custom emoji shortcode immediately after rank token
            if not pet_name:
                for em_code in self._EMOJI_CATCH_RE.findall(seg):
                    if em_code.lower() not in self._NON_PET_SHORTCODES and not self._GEM_TOKEN_RE.match(em_code):
                        pet_name = em_code.replace("_", " ").title()
                        break

            # 3) Plain word after rank token
            if not pet_name:
                cleaned_seg = re.sub(r"<a?:\w+:\d+>", " ", seg)
                cleaned_seg = re.sub(r"[*_~`]+", " ", cleaned_seg).strip()
                word_m = re.match(r"^(?:a|an)?\s*([A-Za-z][A-Za-z '\-]{1,35})", cleaned_seg, re.IGNORECASE)
                if word_m:
                    cand = word_m.group(1).strip()
                    if (
                        cand
                        and cand.lower() not in self._RANK_WORD_SET
                        and cand.lower() not in ("and", "with", "from", "cowoncy", "xp", "pet", "animal")
                        and not self._GEM_TOKEN_RE.match(cand)
                    ):
                        pet_name = cand.title()

            if not pet_name and fallback_animals:
                pet_name = fallback_animals[0]
            if not pet_name:
                pet_name = "Rare Pet"

            matches.append((rank_code, pet_name))

        return matches

    async def _detect_rare_pet_webhook(self, text: str, message):
        """Detect rare pet catches (ranks S, L, F, H, d, B) with 4-layer owo inv rejection."""
        from modules.webhook_manager import (
            RARE_PET_RANKS,
            RARE_PET_RANK_META,
            normalize_pet_ranks,
            resolve_webhook_config,
        )

        low = text.lower()
        if "caught" not in low and "you found" not in low and "hunt is empowered" not in low:
            return

        # Layer 1: Reject inventory/zoo header/balance markers unless explicit hunt context present
        if self._INVENTORY_HEADER_RE.search(text) or self._INVENTORY_BALANCE_RE.search(text):
            if not self._HUNT_CONTEXT_RE.search(text):
                return

        # Layer 2: Reject inventory item tokens (Mgem3, Blank, etc.) unless explicit hunt context present
        if self._INVENTORY_ITEM_RE.search(text) and not self._HUNT_CONTEXT_RE.search(text):
            return

        # Layer 3: Reject generic inventory text without explicit catch phrase
        if "inventory" in low and "caught" not in low and "hunt is empowered" not in low:
            return

        # Layer 4: Extract rare pet matches (filters gem tokens & non-pet shortcodes)
        rare_matches = self._extract_rare_pet_matches(text)
        if not rare_matches:
            return

        wh_cfg = resolve_webhook_config(getattr(self.bot, "config", None))
        enabled_ranks = set(normalize_pet_ranks(wh_cfg.get("pet_ranks", list(RARE_PET_RANKS))))
        filtered = [m for m in rare_matches if m[0] in enabled_ranks]
        if not filtered:
            return

        msg_id = getattr(message, "id", None)
        if msg_id is not None and not self._remember_dedup(self._sent_rare_pet_msg_ids, msg_id):
            return

        best_rank_code, best_pet_name = max(filtered, key=lambda pair: self._RARE_RANK_PRIORITY.get(pair[0], 0))
        rank_emoji, rank_label = RARE_PET_RANK_META.get(best_rank_code, ("🐉", "Legendary"))
        animal_image_url = self.extract_image_url(message)

        user_obj = getattr(self.bot, "user", None)
        uname = getattr(user_obj, "name", None) or getattr(self.bot, "username", "Unknown")
        uid = getattr(user_obj, "id", None) or getattr(self.bot, "user_id", "0")

        await self.bot.send_webhook(
            "rare_pet",
            username=uname,
            userid=uid,
            rank_code=best_rank_code,
            rank_emoji=rank_emoji,
            rank_label=rank_label,
            pet_name=best_pet_name,
            animal_image_url=animal_image_url,
        )

    async def _detect_rare_boxes_webhook(self, text: str, message):
        """Detect Fabled Lootbox / Boss Crate / Crate / Lootbox drops (strictly excludes owo inv & auto_open)."""
        from modules.webhook_manager import RARE_BOX_EMOJIS

        low = text.lower()
        # Strict exclusion: never fire on owo inv / inventory inspection / box-opening messages
        if (
            self._INVENTORY_HEADER_RE.search(text)
            or self._INVENTORY_BALANCE_RE.search(text)
            or self._INVENTORY_ITEM_RE.search(text)
            or "'s inventory" in low
            or "'s zoo" in low
        ):
            return

        if any(
            phrase in low
            for phrase in (
                "you opened",
                "opening a",
                "box contains",
                "crate contains",
                "inside your",
                "don't have any",
                "no lootboxes",
                "no weapon crates",
            )
        ):
            return

        if not any(kw in low for kw in ("found", "received", "dropped", "reward", "quest", "earned", "won")):
            return

        item_name = ""
        if "fabled lootbox" in low or "fabled box" in low:
            item_name = "Fabled Lootbox"
        elif "boss crate" in low:
            item_name = "Boss Crate"
        elif "weapon crate" in low or re.search(r"\bcrate\b", low):
            item_name = "Crate"
        elif re.search(r"\blootbox\b", low):
            item_name = "Lootbox"

        if not item_name:
            return

        msg_id = getattr(message, "id", None)
        if msg_id is not None and not self._remember_dedup(self._sent_rare_box_keys, (msg_id, item_name)):
            return

        if "quest" in low or "checklist" in low:
            drop_source = "Hoàn thành Quest"
        elif "boss" in low:
            drop_source = "Đánh Boss"
        elif "battle" in low or "won" in low:
            drop_source = "Battle"
        else:
            drop_source = "Hunt / Sự kiện"

        item_emoji = RARE_BOX_EMOJIS.get(item_name, "🎁")
        user_obj = getattr(self.bot, "user", None)
        uname = getattr(user_obj, "name", None) or getattr(self.bot, "username", "Unknown")
        uid = getattr(user_obj, "id", None) or getattr(self.bot, "user_id", "0")

        await self.bot.send_webhook(
            "rare_boxes",
            username=uname,
            userid=uid,
            item_name=item_name,
            item_emoji=item_emoji,
            drop_source=drop_source,
        )

    async def _detect_daily_webhook(self, text: str, message):
        """Detect successful daily claim (deduplicated per claim)."""
        low = text.lower()
        if "daily" not in low:
            return
        if "wait" in low and "already" in low:
            return
        if not any(kw in low for kw in ("collected", "claimed", "daily reward", "here is your daily")):
            return

        msg_id = getattr(message, "id", None)
        if msg_id is not None and not self._remember_dedup(self._sent_daily_msg_ids, msg_id):
            return

        now = time.time()
        if now - self._last_daily_webhook_ts < 30.0:
            return
        self._last_daily_webhook_ts = now

        reward_match = re.search(r"([\d,]+)\s*(?:<:cowoncy:\d+>\s*)?cowoncy", text, re.IGNORECASE)
        daily_reward = f"**{reward_match.group(1)} Cowoncy**" if reward_match else "Đã nhận phần thưởng Daily"

        user_obj = getattr(self.bot, "user", None)
        uname = getattr(user_obj, "name", None) or getattr(self.bot, "username", "Unknown")
        uid = getattr(user_obj, "id", None) or getattr(self.bot, "user_id", "0")

        await self.bot.send_webhook(
            "daily",
            username=uname,
            userid=uid,
            daily_reward=daily_reward,
        )

    # ------------------------------------------------------------------
    # OwO response logging
    # ------------------------------------------------------------------

    OWO_LOG_PREVIEW_MAX = 350

    @staticmethod
    def build_owo_preview(message, max_len=350):
        """Build a single-line human-readable summary of an OwO message.

        Combines content, embed title/description/fields, and flattened
        Components V2 text. Whitespace is collapsed and the result capped.
        """
        parts = []
        content = getattr(message, "content", None) or ""
        if content:
            parts.append(content)

        for em in (getattr(message, "embeds", None) or []):
            for attr in ("title", "description"):
                val = getattr(em, attr, None)
                if val:
                    parts.append(str(val))
            author = getattr(em, "author", None)
            a_name = getattr(author, "name", None) if author else None
            if a_name:
                parts.append(str(a_name))
            for f in (getattr(em, "fields", None) or []):
                fname = getattr(f, "name", "") or ""
                fval = getattr(f, "value", "") or ""
                if fname or fval:
                    parts.append(f"{fname}: {fval}")
            footer = getattr(em, "footer", None)
            ftext = getattr(footer, "text", None) if footer else None
            if ftext:
                parts.append(str(ftext))

        raw_components = getattr(message, "_raw_components", None)
        if raw_components is None:
            raw_components = getattr(message, "raw_components", None)
        if raw_components:
            try:
                from component_v2_neura.parser import parse_v2_message, get_flattened_text
                comps = parse_v2_message({"components": raw_components})
                v2_text = get_flattened_text(comps)
                if v2_text:
                    parts.append(v2_text)
            except Exception:
                pass

        text = " | ".join(p for p in parts if p)
        text = re.sub(r"\s+", " ", text).strip()
        if len(text) > max_len:
            text = text[: max_len - 1].rstrip() + "…"
        return text

    def _log_owo_response(self, message, full_content=None):
        """Log OwO reply if directed at this account; dedupe by (id, hash)."""
        try:
            is_dm = getattr(message, "guild", None) is None
            is_mine = False
            try:
                is_mine = bool(self.bot.is_message_for_me(message))
            except Exception:
                is_mine = False
            if not (is_mine or is_dm):
                return False

            preview = self.build_owo_preview(message, self.OWO_LOG_PREVIEW_MAX)
            if not preview:
                return False

            digest = hashlib.sha1(preview.encode("utf-8", "ignore")).hexdigest()[:16]
            key = (getattr(message, "id", None), digest)
            if key in self._logged_owo_msgs:
                return False

            self._logged_owo_msgs[key] = True
            if len(self._logged_owo_msgs) > self._logged_owo_msgs_maxlen:
                # Drop oldest (dict preserves insertion order)
                for old_key in list(self._logged_owo_msgs)[: len(self._logged_owo_msgs) - self._logged_owo_msgs_maxlen]:
                    self._logged_owo_msgs.pop(old_key, None)

            self.bot.log("OWO_MSG", preview)
            return True
        except Exception:
            return False

    def _track_quest_progress(self, desc_contains, count=1, exclude=None):
        quests = self.bot.stats.get('quest_data', [])
        updated = False
        for q in quests:
            if q.get('completed', False):
                continue
            q_desc = q.get('description', '').lower()
            if desc_contains.lower() in q_desc:
                if exclude and exclude.lower() in q_desc:
                    continue
                q['current'] = min(q['total'], q['current'] + count)
                if q['current'] >= q['total']:
                    q['completed'] = True
                    self.bot.log("SUCCESS", f"QUEST COMPLETED: {q['description']}")
                updated = True
        if updated:
            self.bot.stats['quest_data'] = quests

    async def _handle_success(self, content, message):
        now = time.time()
        for cmd_type, triggers in self.success_triggers.items():
            if cmd_type == 'battle':
                continue
            for trigger in triggers:
                if trigger in content:
                    if now - self.last_success_time.get(cmd_type, 0) < 5.0 and cmd_type != 'emote':
                        break
                    self.last_success_time[cmd_type] = now
                    if cmd_type == 'hunt':
                        # NOTE: hunt_count is incremented exactly once on command SEND
                        # (core/state.log_command). Do NOT increment again here on reply.
                        self.bot.log("SUCCESS", f"Hunt confirmed for {self.bot.display_name}")
                        self.bot.acknowledge_response("hunt")
                        self._track_quest_progress("Manually hunt")
                        for q in self.bot.stats.get('quest_data', []):
                            if q.get('completed', False):
                                continue
                            q_desc = q.get('description', '').lower()
                            if "hunt 3 animals that are" in q_desc:
                                match_rank = re.search(r'hunt 3 animals that are\s+(\w+)', q_desc)
                                if match_rank:
                                    target_rank = match_rank.group(1).lower()
                                    if target_rank in content or f":{target_rank}:" in content:
                                        self._track_quest_progress(q.get('description'), count=1)
                    elif cmd_type == 'curse':
                        if self.bot.is_message_for_me(message, role="target", keyword="puts a curse on"):
                            self._track_quest_progress("Have a friend curse you")
                            self.bot.log("SUCCESS", f"Friend Curse confirmed (received) for {self.bot.display_name}")
                    elif cmd_type == 'pray':
                        if self.bot.is_message_for_me(message, role="target", keyword="prays for"):
                            self._track_quest_progress("Have a friend pray to you")
                            self.bot.log("SUCCESS", f"Friend Pray confirmed (received) for {self.bot.display_name}")
                    elif cmd_type == 'cookie':
                        if self.bot.is_message_for_me(message, role="source", keyword="got a cookie from"):
                            self.bot.log("SUCCESS", f"Cookie received confirmed for {self.bot.display_name}")
                            self._track_quest_progress("Receive a cookie from")
                    elif cmd_type == 'emote':
                        if self.bot.is_message_for_me(message, role="source", keyword=trigger.strip()):
                            self._track_quest_progress("Use an action command on someone")
                        elif self.bot.is_message_for_me(message, role="target", keyword=trigger.strip()):
                            self._track_quest_progress("Have a friend use an action command on you")
                    elif cmd_type == 'gamble':
                        self.bot.log("SUCCESS", f"Gamble confirmed for {self.bot.display_name}")
                        self.bot.acknowledge_response("coinflip")
                        self.bot.acknowledge_response("slots")
                        self.bot.acknowledge_response("blackjack")
                        self._track_quest_progress("Gamble")
                    break

    async def _handle_battle_results(self, content, message):
        is_battle_msg = any(trigger in content for trigger in ['goes into battle', 'battle!', 'won in', 'lost in', 'streak:', 'you won', 'you lost', 'wins!'])
        if not is_battle_msg:
            return
        is_for_me = self.bot.is_message_for_me(message)
        if is_for_me:
            now = time.time()
            if now - self.last_success_time.get('battle', 0) > 5.0:
                self.last_success_time['battle'] = now
                # NOTE: battle_count is incremented exactly once on command SEND
                # (core/state.log_command). Do NOT increment again here on reply.
                self.bot.log("SUCCESS", f"Battle confirmed for {self.bot.display_name}")
                self.bot.acknowledge_response("battle")
                if "wins!" in content:
                    self._track_quest_progress("battle with a friend")
                else:
                    self._track_quest_progress("Battle", exclude="friend")

    async def _handle_cooldowns(self, content, message):
        if "slow down~" in content or "too fast for me" in content:
            wait_time = random.uniform(3.0, 5.0)
            capped = self.bot.apply_transient_throttle(wait_time)
            self.bot.log("COOLDOWN", f"Global Throttle: pausing {round(capped, 1)}s")

    @staticmethod
    def extract_cowoncy_balance(text: str) -> int | None:
        """Extract Cowoncy integer balance from OwO text (content, embeds, or Components V2).

        Replaces Discord custom emoji tags ``<:cowoncy:12345>`` with their shortcode name so
        emoji snowflake IDs are never misread as Cowoncy digits.
        """
        if not text:
            return None
        cleaned = re.sub(r"<a?:(\w+):\d+>", r" \1 ", str(text))
        cleaned_low = cleaned.lower()
        if "currently have" not in cleaned_low or "cowoncy" not in cleaned_low:
            return None
        stripped = re.sub(r"[*_~`]+", "", cleaned)
        match = re.search(
            r"currently\s+have\b[^0-9\n]{0,40}([\d,]+)\s*cowoncy\b",
            stripped,
            re.IGNORECASE,
        )
        if not match:
            match = re.search(
                r"currently\s+have\b[^0-9\n]{0,40}([\d,]+)",
                stripped,
                re.IGNORECASE,
            )
        if not match:
            return None
        digits = match.group(1).replace(",", "")
        if not digits.isdigit():
            return None
        return int(digits)

    async def _handle_status_updates(self, content, message):
        """Parse OwO status responses (e.g. ``owo cash``) across content, embeds, and V2."""
        text = self.extract_webhook_text(message) or content or ""
        amount = self.extract_cowoncy_balance(text)
        if amount is None:
            return None

        msg_id = getattr(message, "id", None)
        if msg_id is not None and msg_id == self._last_cash_msg_id:
            return amount
        self._last_cash_msg_id = msg_id

        uid = str(
            getattr(self.bot, "user_id", None)
            or getattr(getattr(self.bot, "user", None), "id", "")
            or ""
        )
        if not uid:
            return amount

        prev_synced = bool(state.account_stats.get(uid, {}).get("cash_synced", False))
        state.update_account_cash(uid, amount, record_history=True, save=True)

        shop_cog = self.bot.get_cog("Shop") if hasattr(self.bot, "get_cog") else None
        if shop_cog is not None and hasattr(shop_cog, "_pending_cash_check"):
            shop_cog._pending_cash_check = False

        if not prev_synced:
            self.bot.log("SYS", f"Initial Cash Balance synced: {amount:,} cowoncy")
        else:
            self.bot.log("INFO", f"Cash Balance synced: {amount:,} cowoncy")
        return amount

    async def _handle_blackjack(self, message):
        if not message.embeds:
            return

        embed = message.embeds[0]

        if not embed.author or not embed.author.name:
            return

        if not embed.author.name.lower().startswith(self.bot.user.name.lower()):
            return

        has_dealer_field = any("dealer" in (field.name or "").lower() for field in embed.fields)
        if not has_dealer_field:
            return

        dealer_points, player_points, is_soft = blackjack_agent.parse_embed(embed.fields)

        if dealer_points is None or player_points is None:
            self.bot.log("WARN", f"Blackjack: Could not parse embed fields: {embed.fields}")
            return

        footer = embed.footer.text if embed.footer else ""
        if any(x in footer for x in ["You won", "You lost", "You tied", "You both bust"]):
            return

        best_move = blackjack_agent.get_best_move(dealer_points, player_points, is_soft)
        self.bot.log("INFO", f"Blackjack Agent: Dealer [{dealer_points}], Player [{player_points}{'*' if is_soft else ''}]. Move -> {best_move}")

        await asyncio.sleep(random.uniform(0.8, 2.2))

        reaction = "👊" if best_move == "HIT" else "🛑"

        try:
            await message.add_reaction(reaction)
            self.bot.log("SUCCESS", f"Blackjack: Played {best_move} (reaction {reaction})")
        except discord.errors.Forbidden:
            self.bot.log("ERROR", "Blackjack: Missing permission to add reactions.")
        except discord.errors.NotFound:
            self.bot.log("ERROR", "Blackjack: Message not found (maybe deleted).")
        except Exception as e:
            self.bot.log("ERROR", f"Blackjack reaction failed: {e}")

async def setup(bot):
    cog = ResponseHandler(bot)
    await bot.add_cog(cog)