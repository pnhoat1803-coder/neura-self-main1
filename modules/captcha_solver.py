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


import os
import io
import asyncio
import threading
import base64
import aiohttp
import numpy as np
from PIL import Image

try:
    import onnxruntime
except ImportError:
    onnxruntime = None


# Credit to Owo-Dusk for onnxmodel https://github.com/owo-dusk/owo-dusk/blob/main/utils/captcha_solver/best.onnx

_SHARED_SESSIONS = {}
_SESSION_LOCK = threading.Lock()


def _shared_session(model_path):
    """One ONNX session per model per process, built lazily on first use.

    Prevents spawning an ONNX thread pool and duplicate model weights per
    account in multi-account workers.
    """
    with _SESSION_LOCK:
        session = _SHARED_SESSIONS.get(model_path)
        if session is None:
            options = onnxruntime.SessionOptions()
            options.intra_op_num_threads = 2
            options.inter_op_num_threads = 1
            try:
                options.add_session_config_entry("session.intra_op.allow_spinning", "0")
            except Exception:
                pass
            session = onnxruntime.InferenceSession(
                model_path,
                options,
                providers=["CPUExecutionProvider"],
            )
            _SHARED_SESSIONS[model_path] = session
        return session


class CaptchaSolver:
    """
    Solves OwO classic letter-word (3-8 char) security captchas.
    Tier 1: Local process-shared ONNX model (best.onnx) with alpha compositing,
            contrast normalization, secondary NMS, confidence filtering, and
            strict expected_length left-to-right x_center ordering.
    Tier 2: Fallback external case-sensitive OCR (YesCaptcha / Anti-Captcha
            ImageToTextTask) when ONNX fails or OwO reports wrong code.
    """

    MIN_LETTERS = 3
    MAX_LETTERS = 8

    def __init__(self, bot):
        self.bot = bot
        self.model_path = os.path.join(self.bot.base_dir, "models", "best.onnx")
        self._session = None
        self._model_ready = False
        self.classes = "abcdefghijklmnopqrstuvwxyz"
        self.conf_threshold = 0.30
        self.img_size = 384

        if onnxruntime:
            self._load_model()
        else:
            self.bot.log("SYS", "onnxruntime not installed. AI Solver disabled.")

    def _load_model(self):
        if not os.path.exists(self.model_path):
            self.bot.log("ERROR", f"AI Model not found at {self.model_path}")
            return

        self._model_ready = True
        self.bot.log("SYS", "AI Captcha Solver initialized.")

    @property
    def onnx_session(self):
        if self._session is None and self._model_ready:
            try:
                self._session = _shared_session(self.model_path)
            except Exception as e:
                self._model_ready = False
                self.bot.log("ERROR", f"Failed to load AI model: {e}")
        return self._session

    def _preprocess_image(self, image_bytes):
        """Decode image, composite alpha onto solid white background, and normalize contrast."""
        img = Image.open(io.BytesIO(image_bytes))
        if img.mode in ("RGBA", "LA", "PA") or (img.mode == "P" and "transparency" in img.info):
            rgba = img.convert("RGBA")
            bg = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
            img = Image.alpha_composite(bg, rgba).convert("RGB")
        else:
            img = img.convert("RGB")

        arr = np.array(img, dtype=np.float32)
        if arr.size > 0:
            lo, hi = np.percentile(arr, (1.0, 99.0))
            if hi - lo >= 10.0 and (lo > 5.0 or hi < 250.0):
                arr = np.clip((arr - lo) * (255.0 / (hi - lo)), 0.0, 255.0)
        return arr.astype(np.uint8)

    def _letterbox(self, img_array, new_size=384, color=(114, 114, 114)):
        """Resize image with padding to maintain aspect ratio."""
        img = Image.fromarray(img_array)
        w, h = img.size
        scale = min(new_size / w, new_size / h)
        nw, nh = int(w * scale), int(h * scale)
        img_resized = img.resize((nw, nh), Image.BILINEAR)

        new_img = Image.new("RGB", (new_size, new_size), color)
        paste_x = (new_size - nw) // 2
        paste_y = (new_size - nh) // 2
        new_img.paste(img_resized, (paste_x, paste_y))

        return np.array(new_img)

    def _get_external_services(self):
        """Retrieve configured image captcha services in priority order.

        Reads keys directly from ``security.captcha_solver`` (including when
        ``service == "tiered"`` and ``web_solver.service`` is unset), and
        honors ``security.captcha_solver.enabled`` for external API calls.
        """
        from core.defaults import get_api_keys, get_captcha_security_cfg

        cfg = getattr(self.bot, "config", {}) or {}
        sec_cfg = get_captcha_security_cfg(cfg)
        solver_cfg = cfg.get("security", {}).get("captcha_solver", {})
        if not isinstance(solver_cfg, dict):
            solver_cfg = {}

        if not sec_cfg.get("auto_solve", True):
            return []

        services = []
        web_solver = getattr(self.bot, "web_solver", None)
        active_service = getattr(web_solver, "service", None)
        if (
            active_service is not None
            and hasattr(active_service, "solve_image")
            and getattr(active_service, "api_key", None)
        ):
            services.append(active_service)

        global_cfg = {}
        if web_solver and hasattr(web_solver, "_global_solver_config"):
            global_cfg = web_solver._global_solver_config() or {}
        use_global = solver_cfg.get("use_global_api_key", True)
        cred_cfg = {}
        if use_global and isinstance(global_cfg, dict):
            cred_cfg.update(global_cfg)
        # Account-level keys always remain available (including tiered mode).
        for k, v in solver_cfg.items():
            if v not in (None, "", []):
                cred_cfg[k] = v

        from modules.services.yescaptcha import YesCaptchaService
        from modules.services.anticaptcha import AntiCaptchaService

        unified_keys = get_api_keys(cfg)
        selected_service = str(cred_cfg.get("service") or sec_cfg.get("service") or "").strip().lower()
        generic_key = str(cred_cfg.get("api_key") or "").strip()

        # YesCaptcha keys
        yes_keys = []
        raw_yes = cred_cfg.get("yescaptcha_api_keys") or []
        if isinstance(raw_yes, (list, tuple)):
            yes_keys.extend(str(k).strip() for k in raw_yes if str(k).strip())
        single_yes = str(cred_cfg.get("yescaptcha_api_key") or unified_keys.get("yescaptcha") or "").strip()
        if not single_yes and selected_service == "yescaptcha" and generic_key:
            single_yes = generic_key
        if single_yes and single_yes not in yes_keys:
            yes_keys.append(single_yes)

        for key in yes_keys:
            if not any(isinstance(s, YesCaptchaService) and s.api_key == key for s in services):
                services.append(YesCaptchaService(self.bot, key, site_key=""))

        # Anti-Captcha key
        anti_key = str(cred_cfg.get("anticaptcha_api_key") or unified_keys.get("anticaptcha") or "").strip()
        if not anti_key and selected_service == "anticaptcha" and generic_key:
            anti_key = generic_key
        if anti_key and not any(isinstance(s, AntiCaptchaService) and s.api_key == anti_key for s in services):
            services.append(AntiCaptchaService(self.bot, anti_key, site_key=""))

        return services

    def _nms(self, detections, iou_thresh=0.45):
        """Non-Maximum Suppression to remove overlapping duplicate boxes for the same letter."""
        if not detections:
            return []
        dets = sorted(detections, key=lambda d: d["conf"], reverse=True)
        keep = []
        for det in dets:
            x1, y1, x2, y2 = det["box"]
            area = max(0.0, x2 - x1) * max(0.0, y2 - y1)
            suppressed = False
            for k in keep:
                kx1, ky1, kx2, ky2 = k["box"]
                karea = max(0.0, kx2 - kx1) * max(0.0, ky2 - ky1)
                ix1, iy1 = max(x1, kx1), max(y1, ky1)
                ix2, iy2 = min(x2, kx2), min(y2, ky2)
                iw, ih = max(0.0, ix2 - ix1), max(0.0, iy2 - iy1)
                intersection = iw * ih
                union = area + karea - intersection
                iou = intersection / union if union > 0 else 0.0
                center_dist = abs(det["cx"] - k["cx"])
                if iou > iou_thresh or center_dist < 12.0:
                    suppressed = True
                    break
            if not suppressed:
                keep.append(det)
        return keep

    def _solve_local_onnx(self, image_bytes, letter_count=5):
        """Local ONNX solver with alpha/contrast preprocessing, NMS, and expected_length enforcement."""
        if not self.onnx_session:
            return None
        try:
            img_array = self._preprocess_image(image_bytes)
        except Exception as e:
            self.bot.log("ERROR", f"Failed to parse image for local solver: {e}")
            return None

        img_lb = self._letterbox(img_array, self.img_size)
        img_lb = img_lb.astype(np.float32) / 255.0
        img_lb = np.transpose(img_lb, (2, 0, 1))
        img_lb = np.expand_dims(img_lb, axis=0)

        input_name = self.onnx_session.get_inputs()[0].name
        outputs = self.onnx_session.run(None, {input_name: img_lb})[0]
        detections_raw = outputs[0]

        expected_length = None
        if letter_count is not None:
            try:
                expected_length = int(letter_count)
            except (TypeError, ValueError):
                expected_length = None

        target_count = expected_length if (expected_length and expected_length > 0) else self.MAX_LETTERS
        thresholds = [self.conf_threshold, 0.20, 0.15]
        best_dets = []
        for thresh in thresholds:
            dets = []
            for det in detections_raw:
                x1, y1, x2, y2, conf, cls_id = det
                if conf < thresh:
                    continue
                cls_idx = int(cls_id)
                if not (0 <= cls_idx < len(self.classes)):
                    continue
                dets.append({
                    "char": self.classes[cls_idx],
                    "conf": float(conf),
                    "cx": float((x1 + x2) / 2),
                    "box": (float(x1), float(y1), float(x2), float(y2)),
                })
            dets = self._nms(dets)
            dets.sort(key=lambda d: d["cx"])
            if expected_length and len(dets) >= expected_length:
                best_dets = dets
                break
            if len(dets) > len(best_dets):
                best_dets = dets

        if not best_dets:
            return None

        if expected_length and len(best_dets) >= expected_length:
            top_k = sorted(best_dets, key=lambda d: d["conf"], reverse=True)[:expected_length]
            best_dets = sorted(top_k, key=lambda d: d["cx"])
        elif len(best_dets) > target_count:
            top_k = sorted(best_dets, key=lambda d: d["conf"], reverse=True)[:target_count]
            best_dets = sorted(top_k, key=lambda d: d["cx"])
        else:
            best_dets.sort(key=lambda d: d["cx"])

        result = "".join(d["char"] for d in best_dets)

        if expected_length is not None and self.MIN_LETTERS <= expected_length <= self.MAX_LETTERS:
            if len(result) != expected_length or not result.isalpha():
                self.bot.log(
                    "WARN",
                    f"Local ONNX Solver rejected partial/invalid prediction '{result}' (expected {expected_length} letters).",
                )
                return None
        elif not result or not result.isalpha() or not (self.MIN_LETTERS <= len(result) <= self.MAX_LETTERS):
            self.bot.log(
                "WARN",
                f"Local ONNX Solver rejected invalid prediction '{result}'.",
            )
            return None

        self.bot.log("SECURITY", f"Local ONNX Solver Predicted: {result}")
        return result

    def _sanitize_letterword_casing(self, text):
        """Sanitize digit confusions in letter-word captchas (e.g. '0' -> 'o'/'O')."""
        if not text:
            return text
        chars = list(text)
        has_upper = any(ch.isupper() for ch in chars)
        for i, c in enumerate(chars):
            if c == '0':
                prev_char = chars[i - 1] if i > 0 else None
                next_char = chars[i + 1] if i < len(chars) - 1 else None
                is_prev_lower = prev_char.islower() if prev_char and prev_char.isalpha() else False
                is_next_lower = next_char.islower() if next_char and next_char.isalpha() else False
                if i == 0 and has_upper:
                    chars[i] = 'O'
                elif is_prev_lower or is_next_lower:
                    chars[i] = 'o'
                else:
                    chars[i] = 'O'
            elif c == '1':
                prev_char = chars[i - 1] if i > 0 else None
                next_char = chars[i + 1] if i < len(chars) - 1 else None
                is_prev_lower = prev_char.islower() if prev_char and prev_char.isalpha() else False
                is_next_lower = next_char.islower() if next_char and next_char.isalpha() else False
                if is_prev_lower or is_next_lower:
                    chars[i] = 'l'
                else:
                    chars[i] = 'I'
            elif c == '5':
                chars[i] = 'S'
            elif c == '8':
                chars[i] = 'B'
        return "".join(chars)

    async def _download_image_bytes(self, url):
        """Download captcha attachment bytes via the bot's proxied session when available."""
        timeout = aiohttp.ClientTimeout(total=20)
        proxy_kwargs = {}
        get_proxy_kwargs = getattr(self.bot, "get_http_proxy_kwargs", None)
        if callable(get_proxy_kwargs):
            proxy_kwargs = get_proxy_kwargs() or {}

        bot_session = getattr(self.bot, "session", None)
        if bot_session is not None and not getattr(bot_session, "closed", False):
            async with bot_session.get(url, timeout=timeout, **proxy_kwargs) as resp:
                if resp.status == 200:
                    return await resp.read()
                return None

        async with aiohttp.ClientSession() as session:
            async with session.get(url, timeout=timeout, **proxy_kwargs) as resp:
                if resp.status == 200:
                    return await resp.read()
                return None

    async def _try_external_services(self, image_bytes, expected_count):
        external_services = self._get_external_services()
        for service in external_services:
            try:
                service_name = service.__class__.__name__
                solution = await service.solve_image(image_bytes, letter_count=expected_count)
                if solution:
                    solution = "".join(solution.split())
                    solution = self._sanitize_letterword_casing(solution)
                    length_ok = (
                        len(solution) == expected_count
                        if (expected_count is not None and self.MIN_LETTERS <= expected_count <= self.MAX_LETTERS)
                        else (self.MIN_LETTERS <= len(solution) <= self.MAX_LETTERS)
                    )
                    if length_ok and solution.isalpha():
                        self.bot.log("SUCCESS", f"{service_name} solved image captcha: {solution}")
                        return solution
                    self.bot.log(
                        "WARN",
                        f"{service_name} returned '{solution}', expected {expected_count} alphabetic characters.",
                    )
            except Exception as exc:
                self.bot.log("WARN", f"{service.__class__.__name__} solve_image failed: {exc}")
        return None

    async def solve_image(self, url, letter_count=5):
        """
        Solve an image captcha for a given URL, file path, base64 string, or bytes.
        Tries local ONNX first on initial attempt (non-blocking via ``asyncio.to_thread``),
        falling back to configured external OCR APIs if ONNX fails or on wrong-code retry.
        """
        expected_count = None
        if letter_count is not None:
            try:
                expected_count = int(letter_count)
            except (TypeError, ValueError):
                expected_count = 5

        image_bytes = None

        if isinstance(url, bytes):
            image_bytes = url
        elif isinstance(url, str) and url.startswith(("http://", "https://")):
            try:
                image_bytes = await self._download_image_bytes(url)
            except Exception as e:
                self.bot.log("ERROR", f"Failed to download captcha image: {e}")
                return None
        elif isinstance(url, str) and os.path.exists(url):
            try:
                with open(url, "rb") as f:
                    image_bytes = f.read()
            except Exception as e:
                self.bot.log("ERROR", f"Failed to read captcha image file: {e}")
                return None
        elif isinstance(url, str):
            try:
                b64_str = url.split(",", 1)[-1] if "," in url else url
                image_bytes = base64.b64decode(b64_str)
            except Exception:
                pass

        if not image_bytes:
            self.bot.log("ERROR", "No valid image data available for captcha solving.")
            return None

        attempts = int(getattr(self.bot, "_captcha_dm_attempts", 0) or 0)
        if attempts <= 1:
            local_ans = await asyncio.to_thread(self._solve_local_onnx, image_bytes, expected_count)
            if local_ans:
                return local_ans
            return await self._try_external_services(image_bytes, expected_count)

        # Retry after wrong-code DM: prefer external OCR APIs, then fall back to ONNX
        ext_ans = await self._try_external_services(image_bytes, expected_count)
        if ext_ans:
            return ext_ans
        return await asyncio.to_thread(self._solve_local_onnx, image_bytes, expected_count)


def setup_solver(bot):
    return CaptchaSolver(bot)
