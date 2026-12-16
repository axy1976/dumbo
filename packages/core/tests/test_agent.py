"""Tests for Dumbo Core agent."""

from dumbo.agent import DumboAgent
from dumbo.config import DumboConfig


def test_mock_chat_returns_response():
    config = DumboConfig()
    config.llm.provider = "mock"
    agent = DumboAgent(config)

    result = agent.chat("Hello, Dumbo!")

    assert result.response
    assert result.emotion is not None
    agent.close()


def test_memory_stores_semantic_fact():
    config = DumboConfig()
    config.llm.provider = "mock"
    agent = DumboAgent(config)

    agent.chat("My name is Alex and I like Python.")
    memories = agent.memory.search("Alex", tier="semantic")

    assert len(memories) >= 1
    agent.close()
