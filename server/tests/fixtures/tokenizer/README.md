# Document tokenizer fixture

These tokenizer files are from `sentence-transformers/all-MiniLM-L6-v2`, revision `1110a243fdf4706b3f48f1d95db1a4f5529b4d41`. They were copied from the existing Hugging Face cache without modification and packaged with the same snapshot paths. The model card declares Apache 2.0, included in `LICENSE`.

Source https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2/tree/1110a243fdf4706b3f48f1d95db1a4f5529b4d41

The archive contains tokenizer configuration, vocabulary, special tokens, model configuration, and the main revision reference. Integration tests extract it into a temporary empty cache and run the production tokenizer offline.
