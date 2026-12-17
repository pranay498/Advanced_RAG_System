from langchain_text_splitters import RecursiveCharacterTextSplitter


def recursive_chunking(text, size=1200, overlap=180):

    splitter = RecursiveCharacterTextSplitter(
        chunk_size=size,
        chunk_overlap=overlap,
        separators=["\n\n", "\n", ". ", " ", ""]
    )

    return splitter.split_text(text)


def chunk_text(text, strategy="recursive"):

    if strategy == "recursive":
        return recursive_chunking(text)

    raise ValueError(f"Unsupported chunking strategy: {strategy}")