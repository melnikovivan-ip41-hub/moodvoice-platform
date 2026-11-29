import os
import pandas as pd
import numpy as np
from datasets import load_dataset, Dataset
from transformers import (
    AutoTokenizer,
    AutoModelForSequenceClassification,
    TrainingArguments,
    Trainer,
)
from sklearn.metrics import f1_score, classification_report

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
BASE_MODEL_PATH = os.path.join(BASE_DIR, "models", "text_emotion_model_xlmr")
OUT_MODEL_PATH = os.path.join(BASE_DIR, "models", "text_emotion_model_xlmr_v2")
UA_CSV_PATH = os.path.join(BASE_DIR, "ua_diary_emotions.csv")

LABEL2ID = {"calm": 0, "joy": 1, "sadness": 2, "stress": 3}
ID2LABEL = {v: k for k, v in LABEL2ID.items()}

GOEMOTIONS_MAP = {
    27: "calm", 23: "calm", 0: "joy", 1: "joy", 4: "joy", 5: "joy", 8: "joy",
    13: "joy", 15: "joy", 17: "joy", 18: "joy", 20: "joy", 21: "joy",
    9: "sadness", 16: "sadness", 24: "sadness", 25: "sadness",
    2: "stress", 3: "stress", 10: "stress", 11: "stress", 12: "stress",
    14: "stress", 19: "stress",
}


def load_cedr_subset(max_per_class=600):
    print("Завантаження CEDR (RU) з Hugging Face...")
    ds = load_dataset("sagteam/cedr_v1", "main", split="train")
    rows = []
    counts = {k: 0 for k in LABEL2ID}

    for item in ds:
        labels = item["labels"]
        text = item["text"].strip()
        if len(text) < 10:
            continue
        if len(labels) == 0:
            lbl = "calm"
        elif labels == [0]:
            lbl = "joy"
        elif labels == [1]:
            lbl = "sadness"
        elif labels == [3] or labels == [4]:
            lbl = "stress"
        else:
            continue

        if counts[lbl] < max_per_class:
            rows.append({"text": text, "label": LABEL2ID[lbl]})
            counts[lbl] += 1

    print(f"CEDR відібрано: {counts}")
    return pd.DataFrame(rows)


def load_goemotions_replay(max_per_class=400):
    print("Завантаження replay-вибірки GoEmotions (EN)...")
    ds = load_dataset("google-research-datasets/go_emotions", "simplified", split="train")
    rows = []
    counts = {k: 0 for k in LABEL2ID}

    for item in ds:
        if len(item["labels"]) != 1:
            continue
        raw_id = item["labels"][0]
        if raw_id not in GOEMOTIONS_MAP:
            continue
        lbl = GOEMOTIONS_MAP[raw_id]
        if counts[lbl] < max_per_class:
            rows.append({"text": item["text"].strip(), "label": LABEL2ID[lbl]})
            counts[lbl] += 1

    print(f"GoEmotions replay відібрано: {counts}")
    return pd.DataFrame(rows)


def load_ua_diary():
    df = pd.read_csv(UA_CSV_PATH)
    df["label"] = df["label"].map(LABEL2ID)
    # Дублюємо x3, щоб цільовий UA-домен мав достатню вагу поряд із CEDR
    return pd.concat([df] * 5, ignore_index=True)


def compute_metrics(eval_pred):
    logits, labels = eval_pred
    preds = np.argmax(logits, axis=-1)
    return {
        "f1_weighted": f1_score(labels, preds, average="weighted"),
        "f1_macro": f1_score(labels, preds, average="macro"),
    }


def main():
    df_cedr = load_cedr_subset(max_per_class=1200)
    df_go = load_goemotions_replay(max_per_class=1000)
    df_ua = load_ua_diary()

    full_df = pd.concat([df_cedr, df_go, df_ua], ignore_index=True).sample(
        frac=1.0, random_state=42
    )
    split_idx = int(len(full_df) * 0.9)
    train_df = full_df.iloc[:split_idx]
    val_df = full_df.iloc[split_idx:]

    print(f"Всього train: {len(train_df)}, val: {len(val_df)}")

    tokenizer = AutoTokenizer.from_pretrained(BASE_MODEL_PATH)
    model = AutoModelForSequenceClassification.from_pretrained(
        BASE_MODEL_PATH,
        num_labels=4,
        id2label=ID2LABEL,
        label2id=LABEL2ID,
    )

    def tokenize(batch):
        return tokenizer(batch["text"], truncation=True, max_length=160, padding="max_length")

    train_ds = Dataset.from_pandas(train_df[["text", "label"]]).map(tokenize, batched=True)
    val_ds = Dataset.from_pandas(val_df[["text", "label"]]).map(tokenize, batched=True)

    args = TrainingArguments(
        output_dir=os.path.join(BASE_DIR, "tmp_finetune_v2"),
        num_train_epochs=4,
        per_device_train_batch_size=16,
        per_device_eval_batch_size=32,
        learning_rate=2e-5,
        warmup_steps=150,
        lr_scheduler_type="cosine",
        weight_decay=0.01,
        eval_strategy="epoch",
        save_strategy="epoch",
        load_best_model_at_end=True,
        metric_for_best_model="f1_weighted",
        fp16=True,
        logging_steps=50,
        report_to="none",
    )

    trainer = Trainer(
        model=model,
        args=args,
        train_dataset=train_ds,
        eval_dataset=val_ds,
        compute_metrics=compute_metrics,
    )

    trainer.train()

    preds_out = trainer.predict(val_ds)
    preds = np.argmax(preds_out.predictions, axis=-1)
    print("\n=== Validation Report (RU + UA + EN) ===")
    print(classification_report(val_df["label"].values, preds, target_names=list(LABEL2ID.keys()), digits=4))

    model.save_pretrained(OUT_MODEL_PATH)
    tokenizer.save_pretrained(OUT_MODEL_PATH)
    print(f"\nГотово! Нову модель збережено в: {OUT_MODEL_PATH}")


if __name__ == "__main__":
    main()