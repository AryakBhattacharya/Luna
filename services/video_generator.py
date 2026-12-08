"""Local video generation service backed by ComfyUI (Wan 2.1/2.2 & LTX-Video)."""

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
import random

from services.comfy_client import ComfyClient

VIDEO_RESOLUTIONS = {
    "16:9 480p (832×480)": (832, 480),
    "9:16 480p (480×832)": (480, 832),
    "1:1 Square (512×512)": (512, 512),
    "16:9 Fast (640×384)": (640, 384),
}


def default_video_output_dir() -> str:
    base = Path.home() / "Videos" / "Luna Generated"
    base.mkdir(parents=True, exist_ok=True)
    return str(base)


@dataclass
class VideoGenResult:
    success: bool
    prompt: str
    model: str = ""
    file_path: str = ""
    file_paths: list[str] = field(default_factory=list)
    seed: int = 0
    width: int = 832
    height: int = 480
    length: int = 49
    fps: int = 16
    error: str = ""


def _target_720p_size(width: int, height: int) -> tuple[int, int]:
    if width > height:
        return 1280, 720
    if height > width:
        return 720, 1280
    return 720, 720


def _attach_video_output(workflow: dict, decode_node_id: str, width: int, height: int, fps: int, prefix: str, upscale_720p: bool):
    images_ref = [decode_node_id, 0]
    if upscale_720p:
        up_w, up_h = _target_720p_size(width, height)
        workflow["14"] = {
            "class_type": "ImageScale",
            "inputs": {
                "image": images_ref,
                "upscale_method": "lanczos",
                "width": up_w,
                "height": up_h,
                "crop": "disabled",
            },
        }
        images_ref = ["14", 0]

    workflow["10"] = {
        "class_type": "CreateVideo",
        "inputs": {"images": images_ref, "fps": float(fps)},
    }
    workflow["11"] = {
        "class_type": "SaveVideo",
        "inputs": {
            "video": ["10", 0],
            "filename_prefix": prefix,
            "format": "mp4",
            "codec": "auto",
        },
    }


def build_wan_workflow(
    unet_name: str,
    clip_name: str,
    vae_name: str,
    prompt: str,
    negative_prompt: str,
    width: int,
    height: int,
    length: int,
    fps: int,
    steps: int,
    cfg: float,
    seed: int,
    start_image_name: str = "",
    upscale_720p: bool = False,
) -> dict:
    unet_node_type = "UnetLoaderGGUF" if unet_name.lower().endswith(".gguf") else "UNETLoader"
    unet_inputs = {"unet_name": unet_name}
    if unet_node_type == "UNETLoader":
        unet_inputs["weight_dtype"] = "fp8_e4m3fn"

    workflow = {
        "1": {"class_type": unet_node_type, "inputs": unet_inputs},
        "2": {
            "class_type": "CLIPLoader",
            "inputs": {"clip_name": clip_name, "type": "wan"},
        },
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": vae_name}},
        "4": {
            "class_type": "CLIPTextEncode",
            "inputs": {"text": prompt, "clip": ["2", 0]},
        },
        "5": {
            "class_type": "CLIPTextEncode",
            "inputs": {"text": negative_prompt, "clip": ["2", 0]},
        },
        "6": {
            "class_type": "ModelSamplingSD3",
            "inputs": {"shift": 8.0, "model": ["1", 0]},
        },
    }

    if start_image_name:
        workflow["12"] = {
            "class_type": "LoadImage",
            "inputs": {"image": start_image_name},
        }
        workflow["7"] = {
            "class_type": "WanImageToVideo",
            "inputs": {
                "positive": ["4", 0],
                "negative": ["5", 0],
                "vae": ["3", 0],
                "width": width,
                "height": height,
                "length": length,
                "batch_size": 1,
                "start_image": ["12", 0],
            },
        }
        pos_ref, neg_ref, latent_ref = ["7", 0], ["7", 1], ["7", 2]
    else:
        workflow["7"] = {
            "class_type": "EmptyHunyuanLatentVideo",
            "inputs": {
                "width": width,
                "height": height,
                "length": length,
                "batch_size": 1,
            },
        }
        pos_ref, neg_ref, latent_ref = ["4", 0], ["5", 0], ["7", 0]

    workflow["8"] = {
        "class_type": "KSampler",
        "inputs": {
            "seed": seed,
            "steps": steps,
            "cfg": cfg,
            "sampler_name": "uni_pc",
            "scheduler": "simple",
            "denoise": 1.0,
            "model": ["6", 0],
            "positive": pos_ref,
            "negative": neg_ref,
            "latent_image": latent_ref,
        },
    }
    workflow["9"] = {
        "class_type": "VAEDecode",
        "inputs": {"samples": ["8", 0], "vae": ["3", 0]},
    }
    _attach_video_output(workflow, "9", width, height, fps, "luna_wan", upscale_720p)
    return workflow


def build_ltx_workflow(
    checkpoint_name: str,
    clip_name: str,
    prompt: str,
    negative_prompt: str,
    width: int,
    height: int,
    length: int,
    fps: int,
    steps: int,
    cfg: float,
    seed: int,
    start_image_name: str = "",
    upscale_720p: bool = False,
) -> dict:
    workflow = {
        "1": {
            "class_type": "CheckpointLoaderSimple",
            "inputs": {"ckpt_name": checkpoint_name},
        },
        "2": {
            "class_type": "CLIPLoader",
            "inputs": {"clip_name": clip_name, "type": "ltxv"},
        },
        "3": {
            "class_type": "CLIPTextEncode",
            "inputs": {"text": prompt, "clip": ["2", 0]},
        },
        "4": {
            "class_type": "CLIPTextEncode",
            "inputs": {"text": negative_prompt, "clip": ["2", 0]},
        },
        "5": {
            "class_type": "LTXVConditioning",
            "inputs": {
                "positive": ["3", 0],
                "negative": ["4", 0],
                "frame_rate": float(fps),
            },
        },
        "6": {
            "class_type": "LTXVScheduler",
            "inputs": {
                "steps": steps,
                "max_shift": 2.05,
                "base_shift": 0.95,
                "stretch": True,
                "terminal": 0.1,
                "latent": ["7", 0],
            },
        },
    }

    if start_image_name:
        workflow["12"] = {
            "class_type": "LoadImage",
            "inputs": {"image": start_image_name},
        }
        workflow["7"] = {
            "class_type": "LTXVImgToVideo",
            "inputs": {
                "positive": ["5", 0],
                "negative": ["5", 1],
                "vae": ["1", 2],
                "image": ["12", 0],
                "width": width,
                "height": height,
                "length": length,
                "batch_size": 1,
                "strength": 0.85,
            },
        }
        pos_ref, neg_ref, latent_ref = ["7", 0], ["7", 1], ["7", 2]
    else:
        workflow["7"] = {
            "class_type": "EmptyLTXVLatentVideo",
            "inputs": {
                "width": width,
                "height": height,
                "length": length,
                "batch_size": 1,
            },
        }
        pos_ref, neg_ref, latent_ref = ["5", 0], ["5", 1], ["7", 0]

    workflow["8"] = {
        "class_type": "SamplerCustom",
        "inputs": {
            "add_noise": True,
            "noise_seed": seed,
            "cfg": cfg,
            "model": ["1", 0],
            "positive": pos_ref,
            "negative": neg_ref,
            "sampler": ["13", 0],
            "sigmas": ["6", 0],
            "latent_image": latent_ref,
        },
    }
    workflow["13"] = {
        "class_type": "KSamplerSelect",
        "inputs": {"sampler_name": "euler"},
    }
    workflow["9"] = {
        "class_type": "VAEDecode",
        "inputs": {"samples": ["8", 0], "vae": ["1", 2]},
    }
    _attach_video_output(workflow, "9", width, height, fps, "luna_ltx", upscale_720p)
    return workflow


def generate_video(
    prompt: str,
    model_name: str,
    pipeline_type: str = "wan",
    negative_prompt: str = "",
    start_image_path: str = "",
    width: int = 832,
    height: int = 480,
    length: int = 49,
    fps: int = 16,
    steps: int = 20,
    cfg: float = 5.0,
    seed: int = -1,
    output_dir: str = "",
    upscale_720p: bool = False,
    unload_ollama: bool = True,
    free_comfy_after: bool = True,
    on_status=None,
    on_progress=None,
    cancel_check=None,
) -> VideoGenResult:
    prompt = (prompt or "").strip()
    if not prompt:
        return VideoGenResult(success=False, prompt="", error="Please enter a prompt.")

    if not model_name:
        return VideoGenResult(
            success=False,
            prompt=prompt,
            error="No video model selected. Place Wan in F:\\Luna Models\\ComfyUI\\models\\diffusion_models or LTX in models\\checkpoints.",
        )

    actual_seed = random.randint(0, 2**32 - 1) if seed is None or seed < 0 else int(seed)
    dest_dir = Path(output_dir or default_video_output_dir())
    dest_dir.mkdir(parents=True, exist_ok=True)

    client = ComfyClient()

    if unload_ollama:
        if on_status:
            on_status("Freeing Ollama VRAM...")
        client.unload_ollama_vram()

    ok, msg = client.start_server(on_status=on_status)
    if not ok:
        return VideoGenResult(success=False, prompt=prompt, model=model_name, error=msg)

    try:
        uploaded_img = ""
        if start_image_path:
            if on_status:
                on_status("Uploading reference image...")
            uploaded_img = client.upload_image(start_image_path)

        encoders = client.list_models("text_encoders") + client.list_models("clip")
        vaes = client.list_models("vae")

        if pipeline_type == "ltx":
            t5 = next((e for e in encoders if "t5" in e.lower()), "")
            if not t5:
                return VideoGenResult(
                    success=False,
                    prompt=prompt,
                    model=model_name,
                    error="LTX-Video requires a T5 text encoder (e.g., t5xxl_fp8_e4m3fn.safetensors) in models/text_encoders.",
                )
            workflow = build_ltx_workflow(
                checkpoint_name=model_name,
                clip_name=t5,
                prompt=prompt,
                negative_prompt=negative_prompt,
                width=width,
                height=height,
                length=length,
                fps=fps,
                steps=steps,
                cfg=cfg,
                seed=actual_seed,
                start_image_name=uploaded_img,
                upscale_720p=upscale_720p,
            )
        else:
            wan_clip = next((e for e in encoders if "umt5" in e.lower() or "wan" in e.lower()), "")
            wan_vae = next((v for v in vaes if "wan" in v.lower()), vaes[0] if vaes else "")
            if not (wan_clip and wan_vae):
                return VideoGenResult(
                    success=False,
                    prompt=prompt,
                    model=model_name,
                    error="Wan requires umt5_xxl text encoder in models/text_encoders and wan_2.1_vae.safetensors in models/vae.",
                )
            workflow = build_wan_workflow(
                unet_name=model_name,
                clip_name=wan_clip,
                vae_name=wan_vae,
                prompt=prompt,
                negative_prompt=negative_prompt,
                width=width,
                height=height,
                length=length,
                fps=fps,
                steps=steps,
                cfg=cfg,
                seed=actual_seed,
                start_image_name=uploaded_img,
                upscale_720p=upscale_720p,
            )

        if on_status:
            on_status("Queueing video workflow...")
        history = client.run_workflow(
            workflow,
            on_status=on_status,
            on_progress=on_progress,
            cancel_check=cancel_check,
        )

        saved_files = []
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        outputs = history.get("outputs", {})
        for node_out in outputs.values():
            items = (
                node_out.get("videos", [])
                or node_out.get("gifs", [])
                or node_out.get("images", [])
            )
            for item in items:
                ext = Path(item["filename"]).suffix or ".mp4"
                idx = len(saved_files) + 1
                local_path = dest_dir / f"luna_vid_{ts}_{actual_seed}_{idx}{ext}"
                saved_files.append(client.download_output(item, str(local_path)))

        if not saved_files:
            return VideoGenResult(
                success=False,
                prompt=prompt,
                model=model_name,
                error="ComfyUI finished without returning any output video.",
            )

        out_w, out_h = _target_720p_size(width, height) if upscale_720p else (width, height)
        return VideoGenResult(
            success=True,
            prompt=prompt,
            model=model_name,
            file_path=saved_files[0],
            file_paths=saved_files,
            seed=actual_seed,
            width=out_w,
            height=out_h,
            length=length,
            fps=fps,
        )
    except Exception as exc:
        return VideoGenResult(success=False, prompt=prompt, model=model_name, error=str(exc))
    finally:
        if free_comfy_after:
            client.free_memory(unload_models=True)
