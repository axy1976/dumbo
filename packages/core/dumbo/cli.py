"""Command-line interface for Dumbo Core."""

from __future__ import annotations

from pathlib import Path

import json
import typer
from rich.console import Console
from rich.panel import Panel
from rich.text import Text

from dumbo.agent import DumboAgent
from dumbo.config import DumboConfig, RECOMMENDED_MODELS, TTS_BACKENDS

app = typer.Typer(help="Dumbo — your local second brain.")
console = Console()


@app.command()
def chat(
    model: str | None = typer.Option(None, "--model", "-m", help="Model provider: mock, llama-cpp, mlx"),
    interactive: bool = typer.Option(True, "--interactive/--no-interactive", help="Interactive REPL mode"),
) -> None:
    """Start chatting with Dumbo."""
    config = DumboConfig()
    if model:
        config.llm.provider = model

    agent = DumboAgent(config)
    provider = config.llm.provider

    console.print(Panel.fit(
        f"🧠 Dumbo v0.1.0 — Local-First Second Brain\n"
        f"LLM provider: [bold]{provider}[/bold] | Mode: {'mock' if provider == 'mock' else 'live'}\n"
        f"Type '/quit' to exit.",
        title="Dumbo",
    ))

    if not interactive:
        return

    while True:
        try:
            user = console.input("\n[bold blue]You:[/bold blue] ")
        except (KeyboardInterrupt, EOFError):
            console.print("\n👋 Goodbye!")
            break

        if user.strip().lower() in {"/quit", "/exit", "quit", "exit"}:
            console.print("👋 Goodbye!")
            break

        result = agent.chat(user)

        # Emotion badge
        e = result.emotion
        mood = (
            "😊" if e.valence > 0.3 else "😔" if e.valence < -0.3 else "😐"
        )
        console.print(
            Panel(
                result.response,
                title=f"Dumbo {mood}",
                subtitle=f"memories used: {len(result.memories_used)} | fallback: {result.fallback}",
            )
        )

    agent.close()


@app.command()
def speak(
    text: str = typer.Argument(..., help="Text for Dumbo to speak"),
    output: str = typer.Option("dumbo_response.wav", "--output", "-o", help="Output WAV file"),
    provider: str = typer.Option(None, "--provider", "-p", help="TTS provider: mock, piper, xtts_v2"),
) -> None:
    """Synthesize text to speech using your custom voice."""
    config = DumboConfig()
    if provider:
        config.voice.tts_provider = provider

    agent = DumboAgent(config)
    output_path = str(Path(output).expanduser())

    result = agent.tts.synthesize(text, output_path)

    if result.audio_path:
        console.print(Panel.fit(
            f"🎙️ Dumbo spoke: {text}\n"
            f"Audio saved to: [bold]{result.audio_path}[/bold]\n"
            f"Provider: {result.provider} | Duration: {result.duration_seconds:.1f}s",
            title="Dumbo Voice",
        ))
    else:
        console.print(Panel.fit(
            f"🎙️ Dumbo (mock): {text}\n"
            f"No audio synthesized — install a TTS provider (piper or xtts_v2).",
            title="Dumbo Voice",
        ))

    agent.close()


@app.command()
def voice(
    audio: str = typer.Argument(..., help="Path to your input WAV file"),
    output: str = typer.Option("dumbo_response.wav", "--output", "-o", help="Output response WAV file"),
) -> None:
    """Full voice pipeline: STT → LLM → TTS (your custom voice)."""
    config = DumboConfig()
    agent = DumboAgent(config)
    output_path = str(Path(output).expanduser())

    result = agent.voice_chat(audio, output_path)

    # Show what was heard
    console.print(Panel(
        f"You said: [bold]{result.response}[/bold]",
        title="Dumbo heard (STT)",
    ))

    # Emotion badge
    e = result.emotion
    mood = (
        "😊" if e.valence > 0.3 else "😔" if e.valence < -0.3 else "😐"
    )
    console.print(
        Panel(
            result.response,
            title=f"Dumbo {mood}",
            subtitle=f"memories used: {len(result.memories_used)} | fallback: {result.fallback}",
        )
    )

    if result.audio_path:
        console.print(f"🎙️ Response audio saved to: [bold]{result.audio_path}[/bold]")
    else:
        console.print("🔇 No audio synthesized — install a TTS provider.")

    agent.close()


@app.command()
def config() -> None:
    """Show current configuration."""
    cfg = DumboConfig()
    console.print(f"Data dir: {cfg.data_dir}")
    console.print(f"LLM: {cfg.llm.provider} @ {cfg.llm.model_path or 'default'}")
    console.print(f"Memory DB: {cfg.memory.db_path}")
    console.print(f"Emotions: {cfg.emotion.enabled}")
    console.print(f"STT: {cfg.voice.stt_provider}")
    console.print(f"TTS: {cfg.voice.tts_provider} (voice: {cfg.voice.kokoro_voice})")
    console.print(f"Reference voice: {cfg.voice.reference_voice_wav}")


@app.command()
def models() -> None:
    """List recommended free local models for Dumbo."""
    console.print(Panel.fit("📦 Recommended Local Models (All Free)", title="Dumbo Models"))

    console.print("\n[bold]LLM Models:[/bold]")
    for name, info in RECOMMENDED_MODELS.items():
        console.print(
            f"  • {name}: {info['size_mb']} MB, {info['quant']}, "
            f"~{info['ram_min_gb']} GB RAM — {info['note']}"
        )

    console.print("\n[bold]TTS Backends:[/bold]")
    for name, info in TTS_BACKENDS.items():
        clone = " (voice cloning)" if info["voice_cloning"] else ""
        console.print(
            f"  • {name}: {info['size_mb']} MB, {info['license']}{clone} — {info['note']}"
        )


@app.command()
def mcp(
    list_servers: bool = typer.Option(False, "--list", "-l", help="List configured MCP servers"),
    config_path: str | None = typer.Option(None, "--config", "-c", help="Path to MCP config JSON"),
) -> None:
    """Manage MCP (Model Context Protocol) server connections."""
    client = MCPClient(config_path)

    if list_servers:
        servers = client.list_servers()
        if servers:
            console.print("[bold]Configured MCP servers:[/bold]")
            for name in servers:
                server = client.servers[name]
                status = "enabled" if server.enabled else "disabled"
                console.print(f"  • {name} ({status}): {server.command} {' '.join(server.args)}")
                if server.tools:
                    for tool in server.tools:
                        console.print(f"      - {tool.name}: {tool.description}")
        else:
            console.print("No MCP servers configured. Create ~/.dumbo/mcp.json")
        return

    console.print("MCP client ready. Use --list to see configured servers.")
    console.print("Example ~/.dumbo/mcp.json:")
    console.print(json.dumps({
        "mcpServers": {
            "filesystem": {
                "command": "npx",
                "args": ["@modelcontextprotocol/server-filesystem", "/Users/axyzpro/Documents"],
                "enabled": True
            }
        }
    }, indent=2))


if __name__ == "__main__":
    app()
