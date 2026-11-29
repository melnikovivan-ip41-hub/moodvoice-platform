import os
import random
import numpy as np
import torch
from datasets import load_dataset, Dataset
from sklearn.metrics import classification_report, confusion_matrix, f1_score
from transformers import (
    AutoTokenizer,
    AutoModelForSequenceClassification,
    Trainer,
    TrainingArguments,
)

MODEL_NAME = "xlm-roberta-base"
OUTPUT_DIR = "models/text_emotion_model_xlmr"

# Єдиний порядок класів, що відповідає MoodVoice
LABELS = ["calm", "joy", "sadness", "stress"]
LABEL2ID = {label: idx for idx, label in enumerate(LABELS)}
ID2LABEL = {idx: label for idx, label in enumerate(LABELS)}

# Очищений мапінг емоцій GoEmotions -> 4 цільові класи
GO_EMOTIONS_MAP = {
    "calm": {"neutral", "relief"},
    "joy": {"joy", "amusement", "excitement", "gratitude", "love", "optimism", "pride"},
    "sadness": {"sadness", "grief", "remorse"},
    "stress": {"fear", "nervousness", "anger", "disgust"},
}


def map_split(raw_split, label_names, max_per_class=None, seed=42):
    """Фільтрує однозначні приклади GoEmotions та мапить їх на 4 класи."""
    buckets = {label: [] for label in LABELS}

    for row in raw_split:
        if len(row["labels"]) != 1:
            continue
        raw_name = label_names[row["labels"][0]]
        for target_label, source_set in GO_EMOTIONS_MAP.items():
            if raw_name in source_set:
                buckets[target_label].append({"text": row["text"], "label": LABEL2ID[target_label]})
                break

    rng = random.Random(seed)
    combined = []
    for label, items in buckets.items():
        rng.shuffle(items)
        if max_per_class:
            items = items[:max_per_class]
        combined.extend(items)
        print(f"  {label}: {len(items)} прикладів")

    rng.shuffle(combined)
    return Dataset.from_list(combined)


def compute_metrics(eval_pred):
    logits, labels = eval_pred
    preds = np.argmax(logits, axis=-1)
    return {
        "weighted_f1": f1_score(labels, preds, average="weighted"),
        "macro_f1": f1_score(labels, preds, average="macro"),
    }


def main():
    device = "cuda" if torch.cuda.is_available() else "cpu"
    print(f"Пристрій для навчання: {device}")

    print("Завантаження датасету GoEmotions...")
    raw_ds = load_dataset("google-research-datasets/go_emotions", "simplified")
    label_names = raw_ds["train"].features["labels"].feature.names

    print("Підготовка train вибірки:")
    train_ds = map_split(raw_ds["train"], label_names, max_per_class=2500)
    print("Підготовка validation вибірки:")
    val_ds = map_split(raw_ds["validation"], label_names, max_per_class=400)
    print("Підготовка test вибірки:")
    test_ds = map_split(raw_ds["test"], label_names, max_per_class=400)

    tokenizer = AutoTokenizer.from_pretrained(MODEL_NAME)

    def tokenize(batch):
        return tokenizer(batch["text"], truncation=True, padding="max_length", max_length=160)

    train_tok = train_ds.map(tokenize, batched=True)
    val_tok = val_ds.map(tokenize, batched=True)
    test_tok = test_ds.map(tokenize, batched=True)

    model = AutoModelForSequenceClassification.from_pretrained(
        MODEL_NAME,
        num_labels=len(LABELS),
        id2label=ID2LABEL,
        label2id=LABEL2ID,
    )

    training_args = TrainingArguments(
        output_dir="./tmp_text_checkpoints_xlmr",
        eval_strategy="epoch",
        save_strategy="epoch",
        learning_rate=2e-5,
        warmup_steps=100,
        per_device_train_batch_size=32,
        per_device_eval_batch_size=64,
        num_train_epochs=4,
        weight_decay=0.01,
        load_best_model_at_end=True,
        metric_for_best_model="weighted_f1",
        fp16=torch.cuda.is_available(),
        logging_steps=50,
        report_to="none",
    )

    trainer = Trainer(
        model=model,
        args=training_args,
        train_dataset=train_tok,
        eval_dataset=val_tok,
        compute_metrics=compute_metrics,
    )

    print("Старт донавчання xlm-roberta-base...")
    trainer.train()

    print("\n=== Оцінка на тестовій вибірці (xlm-roberta-base) ===")
    preds_output = trainer.predict(test_tok)
    y_pred = np.argmax(preds_output.predictions, axis=-1)
    y_true = preds_output.label_ids

    wf1 = f1_score(y_true, y_pred, average="weighted")
    print(f"Weighted F1: {wf1:.4f} ({wf1 * 100:.2f}%)")
    print("\nЗвіт класифікації (Classification Report):")
    print(classification_report(y_true, y_pred, target_names=LABELS, digits=4))
    print("Матриця помилок (Confusion Matrix, рядки=істинні, стовпці=передбачені):")
    print(confusion_matrix(y_true, y_pred))

    os.makedirs(OUTPUT_DIR, exist_ok=True)
    trainer.save_model(OUTPUT_DIR)
    tokenizer.save_pretrained(OUTPUT_DIR)
    print(f"\nМодель збережено в {OUTPUT_DIR}")


if __name__ == "__main__":
    main()