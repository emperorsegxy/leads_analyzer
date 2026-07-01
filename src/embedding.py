from dotenv import load_dotenv
from openai import OpenAI

load_dotenv(verbose=True)

openai_client = OpenAI()

def embed(docs: list[str]) -> list[float]:
    res = openai_client.embeddings.create(model="text-embedding-3-small", input=docs)
    print(res)

    return res.data[0].embedding

if __name__ == "__main__":
    text = ['let her run', 'from all the worries']
    embedded_chunks = embed(text)
    print(embedded_chunks)