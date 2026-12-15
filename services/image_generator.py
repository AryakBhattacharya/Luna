"""Local image generation service backed by ComfyUI."""

from dataclasses import dataclass, field
from datetime import datetime
import os
from pathlib import Path
import random

from services.comfy_client import ComfyClient

ASPECT_RATIOS = {
    "1:1 (1024×1024)": (1024, 1024),
    "16:9 (1344×768)": (1344, 768),
    "9:16 (768×1344)": (768, 1344),
    "4:3 (1152×896)": (1152, 896),
    "3:4 (896×1152)": (896, 1152),
    "Fast 1:1 (768×768)": (768, 768),
}


def default_image_output_dir() -> str:
    base = Path.home() / "Pictures" / "Luna Generated"
    base.mkdir(parents=True, exist_ok=True)
    return str(base)


@dataclass
class ImageGenResult:
    success: bool
    prompt: str
    model: str = ""
    file_path: str = ""
    file_paths: list[str] = field(default_factory=list)
    seed: int = 0
    width: int = 1024
    height: int = 1024
    error: str = ""


def build_sdxl_workflow(
    checkpoint: str,
    prompt: str,
    negative_prompt: str,
    width: int,
    height: int,
    steps: int,
    cfg: float,
    seed: int,
    batch_size: int = 1,
    sampler_name: str = "dpmpp_2m",
    scheduler: str = "karras",
) -> dict:
    return {
        "4": {
            "class_type": "CheckpointLoaderSimple",
            "inputs": {"ckpt_name": checkpoint},
        },
        "5": {
            "class_type": "EmptyLatentImage",
            "inputs": {"width": width, "height": height, "batch_size": batch_size},
        },
        "6": {
            "class_type": "CLIPTextEncode",
            "inputs": {"text": prompt, "clip": ["4", 1]},
        },
        "7": {
            "class_type": "CLIPTextEncode",
            "inputs": {"text": negative_prompt, "clip": ["4", 1]},
        },
        "3": {
            "class_type": "KSampler",
            "inputs": {
                "seed": seed,
                "steps": steps,
                "cfg": cfg,
                "sampler_name": sampler_name,
                "scheduler": scheduler,
                "denoise": 1.0,
                "model": ["4", 0],
                "positive": ["6", 0],
                "negative": ["7", 0],
                "latent_image": ["5", 0],
            },
        },
        "8": {
            "class_type": "VAEDecode",
            "inputs": {"samples": ["3", 0], "vae": ["4", 2]},
        },
        "9": {
            "class_type": "SaveImage",
            "inputs": {"filename_prefix": "luna_img", "images": ["8", 0]},
        },
    }


def build_flux_workflow(
    unet_name: str,
    clip_l_name: str,
    t5_name: str,
    vae_name: str,
    prompt: str,
    width: int,
    height: int,
    steps: int,
    cfg: float,
    seed: int,
    batch_size: int = 1,
) -> dict:
    unet_node_type = "UnetLoaderGGUF" if unet_name.lower().endswith(".gguf") else "UNETLoader"
    unet_inputs = {"unet_name": unet_name}
    if unet_node_type == "UNETLoader":
        unet_inputs["weight_dtype"] = "fp8_e4m3fn"

    return {
        "1": {"class_type": unet_node_type, "inputs": unet_inputs},
        "2": {
            "class_type": "DualCLIPLoader",
            "inputs": {
                "clip_name1": clip_l_name,
                "clip_name2": t5_name,
                "type": "flux",
            },
        },
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": vae_name}},
        "4": {
            "class_type": "CLIPTextEncode",
            "inputs": {"text": prompt, "clip": ["2", 0]},
        },
        "5": {
            "class_type": "CLIPTextEncode",
            "inputs": {"text": "", "clip": ["2", 0]},
        },
        "6": {
            "class_type": "EmptySD3LatentImage",
            "inputs": {"width": width, "height": height, "batch_size": batch_size},
        },
        "7": {
            "class_type": "KSampler",
            "inputs": {
                "seed": seed,
                "steps": steps,
                "cfg": cfg,
                "sampler_name": "euler",
                "scheduler": "simple",
                "denoise": 1.0,
                "model": ["1", 0],
                "positive": ["4", 0],
                "negative": ["5", 0],
                "latent_image": ["6", 0],
            },
        },
        "8": {
            "class_type": "VAEDecode",
            "inputs": {"samples": ["7", 0], "vae": ["3", 0]},
        },
        "9": {
            "class_type": "SaveImage",
            "inputs": {"filename_prefix": "luna_flux", "images": ["8", 0]},
        },
    }


def generate_image(
    prompt: str,
    model_name: str,
    pipeline_type: str = "sdxl",
    negative_prompt: str = "",
    width: int = 1024,
    height: int = 1024,
    steps: int = 25,
    cfg: float = 6.5,
    seed: int = -1,
    batch_size: int = 1,
    sampler_name: str = "dpmpp_2m",
    scheduler: str = "karras",
    output_dir: str = "",
    unload_ollama: bool = True,
    free_comfy_after: bool = True,
    on_status=None,
    on_progress=None,
    cancel_check=None,
) -> ImageGenResult:
    prompt = (prompt or "").strip()
    if not prompt:
        return ImageGenResult(success=False, prompt="", error="Please enter a prompt.")

    if not model_name:
        return ImageGenResult(
            success=False,
            prompt=prompt,
            error="No image model selected. Place a checkpoint in F:\\Luna Models\\ComfyUI\\models\\checkpoints (SDXL) or diffusion_models (FLUX).",
        )

    actual_seed = random.randint(0, 2**32 - 1) if seed is None or seed < 0 else int(seed)
    dest_dir = Path(output_dir or default_image_output_dir())
    dest_dir.mkdir(parents=True, exist_ok=True)

    client = ComfyClient()

    if unload_ollama:
        if on_status:
            on_status("Freeing Ollama VRAM...")
        client.unload_ollama_vram()

    ok, msg = client.start_server(on_status=on_status)
    if not ok:
        return ImageGenResult(success=False, prompt=prompt, model=model_name, error=msg)

    try:
        if pipeline_type == "flux":
            encoders = client.list_models("text_encoders") + client.list_models("clip")
            vaes = client.list_models("vae")
            clip_l = next((e for e in encoders if "clip_l" in e.lower()), "")
            t5 = next((e for e in encoders if "t5" in e.lower()), "")
            vae = next((v for v in vaes if "ae" in v.lower() or "flux" in v.lower()), vaes[0] if vaes else "")
            if not (clip_l and t5 and vae):
                return ImageGenResult(
                    success=False,
                    prompt=prompt,
                    model=model_name,
                    error="FLUX requires clip_l + t5xxl in models/text_encoders and ae.safetensors in models/vae.",
                )
            workflow = build_flux_workflow(
                unet_name=model_name,
                clip_l_name=clip_l,
                t5_name=t5,
                vae_name=vae,
                prompt=prompt,
                width=width,
                height=height,
                steps=steps,
                cfg=1.0 if cfg > 2.5 else cfg,
                seed=actual_seed,
                batch_size=batch_size,
            )
        else:
            workflow = build_sdxl_workflow(
                checkpoint=model_name,
                prompt=prompt,
                negative_prompt=negative_prompt,
                width=width,
                height=height,
                steps=steps,
                cfg=cfg,
                seed=actual_seed,
                batch_size=batch_size,
                sampler_name=sampler_name,
                scheduler=scheduler,
            )

        if on_status:
            on_status("Queueing image workflow...")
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
            for img_info in node_out.get("images", []):
                ext = Path(img_info["filename"]).suffix or ".png"
                idx = len(saved_files) + 1
                local_path = dest_dir / f"luna_img_{ts}_{actual_seed}_{idx}{ext}"
                saved_files.append(client.download_output(img_info, str(local_path)))

        if not saved_files:
            return ImageGenResult(
                success=False,
                prompt=prompt,
                model=model_name,
                error="ComfyUI finished without returning any output images.",
            )

        return ImageGenResult(
            success=True,
            prompt=prompt,
            model=model_name,
            file_path=saved_files[0],
            file_paths=saved_files,
            seed=actual_seed,
            width=width,
            height=height,
        )
    except Exception as exc:
        return ImageGenResult(success=False, prompt=prompt, model=model_name, error=str(exc))
    finally:
        if free_comfy_after:
            client.free_memory(unload_models=True)
