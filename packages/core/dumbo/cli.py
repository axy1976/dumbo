"""Command-line interface for Dumbo Core."""

from __future__ import annotations

import typer
from rich.console import Console
from rich.panel import Panel
from rich.text import Text

from dumbo.agent import DumboAgent
from dumbo.config import DumboConfig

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
def config() -> None:
    """Show current configuration."""
    cfg = DumboConfig()
    console.print(f"Data dir: {cfg.data_dir}")
    console.print(f"LLM: {cfg.llm.provider} @ {cfg.llm.model_path or 'default'}")
    console.print(f"Memory DB: {cfg.memory.db_path}")
    console.print(f"Emotions: {cfg.emotion.enabled}")
    console.print(f"Voice TTS: {cfg.voice.tts_provider}")


if __name__ == "__main__":
    app()
