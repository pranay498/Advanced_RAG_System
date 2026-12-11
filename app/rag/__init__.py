def chat(*args, **kwargs):
    from app.graph import chat as graph_chat
    return graph_chat(*args, **kwargs)


__all__ = ["chat"]
