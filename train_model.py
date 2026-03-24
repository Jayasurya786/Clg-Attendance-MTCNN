import os
import cv2
import numpy as np
import pickle
import json
from datetime import datetime
from sklearn.model_selection import train_test_split
from sklearn.svm import SVC
from sklearn.preprocessing import LabelEncoder
from sklearn.preprocessing import StandardScaler
from sklearn.pipeline import make_pipeline
from sklearn.metrics import precision_score


DATASET_PATH = os.getenv("FACES_DIR", "faces")
MODEL_PATH = os.getenv("MODEL_PATH", os.path.join("model", "lbph_face_model.yml"))
LABEL_ENCODER_PATH = os.getenv("ENCODER_PATH", os.path.join("model", "label_encoder.pkl"))
METADATA_PATH = os.getenv("MODEL_METADATA_PATH", os.path.join("model", "model_metadata.json"))
FACE_ALGORITHM = str(os.getenv("FACE_ALGORITHM", "lbph")).strip().lower()
LBPH_CONFIDENCE_MAX = float(os.getenv("LBPH_CONFIDENCE_MAX", "75.0"))

MIN_MODEL_ACCURACY = float(os.getenv("MIN_MODEL_ACCURACY", "0.50"))
MIN_MODEL_PRECISION = float(os.getenv("MIN_MODEL_PRECISION", "0.50"))
MAX_ACCURACY_DROP = float(os.getenv("MAX_ACCURACY_DROP", "0.08"))
MAX_PRECISION_DROP = float(os.getenv("MAX_PRECISION_DROP", "0.10"))
MIN_MODEL_SAMPLES = int(os.getenv("MIN_MODEL_SAMPLES", "20"))
MIN_MODEL_CLASSES = int(os.getenv("MIN_MODEL_CLASSES", "2"))
ALLOW_DUMMY_TRAINING_DATA = str(os.getenv("ALLOW_DUMMY_TRAINING_DATA", "false")).strip().lower() in (
    "1",
    "true",
    "yes",
    "on",
)


def create_dummy_data():
    if not ALLOW_DUMMY_TRAINING_DATA:
        return

    if not os.path.exists(DATASET_PATH):
        os.makedirs(DATASET_PATH)

    users = os.listdir(DATASET_PATH)
    if len(users) < 2:
        print("[INFO] Creating dummy users and images...")
        for i in range(2):
            user_folder = os.path.join(DATASET_PATH, f"dummy_user_{i+1}")
            os.makedirs(user_folder, exist_ok=True)
            for img_num in range(5):
                dummy_img = np.random.randint(0, 255, (100, 100), dtype=np.uint8)
                cv2.imwrite(os.path.join(user_folder, f"{img_num}.jpg"), dummy_img)


def preprocess_face_image(gray_img):
    if gray_img is None:
        return None
    try:
        resized = cv2.resize(gray_img, (100, 100))
        normalized = cv2.equalizeHist(resized)
        return normalized
    except Exception:
        return None


def load_dataset():
    print("[INFO] Loading dataset...")
    faces, labels = [], []

    if not os.path.isdir(DATASET_PATH):
        return np.array([]), np.array([])

    for person in os.listdir(DATASET_PATH):
        person_path = os.path.join(DATASET_PATH, person)
        if not os.path.isdir(person_path):
            continue

        if person.startswith("dummy_user_"):
            continue

        label = (person or "").strip()
        if not label:
            continue

        for image_name in os.listdir(person_path):
            image_path = os.path.join(person_path, image_name)
            img = cv2.imread(image_path, cv2.IMREAD_GRAYSCALE)
            img = preprocess_face_image(img)
            if img is None:
                continue
            faces.append(img)
            labels.append(label)

    return np.array(faces), np.array(labels)


def has_lbph_support():
    return hasattr(cv2, "face") and hasattr(cv2.face, "LBPHFaceRecognizer_create")


def train_lbph(faces, y_encoded):
    indices = np.arange(len(y_encoded))
    _, class_counts = np.unique(y_encoded, return_counts=True)
    use_stratify = bool(len(class_counts) and int(class_counts.min()) >= 2)
    test_size = 0.2 if len(indices) >= 10 else 0.3

    train_idx, test_idx = train_test_split(
        indices,
        test_size=test_size,
        random_state=42,
        stratify=y_encoded if use_stratify else None,
    )

    train_faces = [faces[i] for i in train_idx]
    train_labels = np.array([int(y_encoded[i]) for i in train_idx], dtype=np.int32)
    test_faces = [faces[i] for i in test_idx]
    test_labels = np.array([int(y_encoded[i]) for i in test_idx], dtype=np.int32)

    recognizer = cv2.face.LBPHFaceRecognizer_create(radius=1, neighbors=8, grid_x=8, grid_y=8)
    recognizer.train(train_faces, train_labels)

    preds = []
    for img in test_faces:
        pred, _ = recognizer.predict(img)
        preds.append(int(pred))

    y_pred = np.array(preds, dtype=np.int32)
    acc = float((y_pred == test_labels).mean())
    prec = float(precision_score(test_labels, y_pred, average="macro", zero_division=0))
    return recognizer, acc, prec


def train_svm(faces, y_encoded):
    X = faces.reshape(faces.shape[0], -1)
    _, class_counts = np.unique(y_encoded, return_counts=True)
    use_stratify = bool(len(class_counts) and int(class_counts.min()) >= 2)
    test_size = 0.2 if len(y_encoded) >= 10 else 0.3

    X_train, X_test, y_train, y_test = train_test_split(
        X,
        y_encoded,
        test_size=test_size,
        random_state=42,
        stratify=y_encoded if use_stratify else None,
    )

    model = make_pipeline(
        StandardScaler(),
        SVC(kernel="rbf", C=5.0, gamma="scale", probability=True, class_weight="balanced"),
    )
    model.fit(X_train, y_train)

    y_pred = model.predict(X_test)
    acc = float(model.score(X_test, y_test))
    prec = float(precision_score(y_test, y_pred, average="macro", zero_division=0))
    return model, acc, prec


def add_unknown_class_for_svm(faces, labels):
    if faces.size == 0:
        return faces, labels

    extra_count = max(12, min(36, int(len(labels))))
    synthetic_faces = []
    synthetic_labels = []

    for _ in range(extra_count):
        noise = np.random.randint(0, 256, (100, 100), dtype=np.uint8)
        noise = cv2.GaussianBlur(noise, (5, 5), 0)
        synthetic_faces.append(noise)
        synthetic_labels.append("__unknown__")

    faces_aug = np.concatenate([faces, np.array(synthetic_faces)], axis=0)
    labels_aug = np.concatenate([labels, np.array(synthetic_labels)], axis=0)
    return faces_aug, labels_aug


def load_existing_metadata():
    if not os.path.exists(METADATA_PATH):
        return None
    try:
        with open(METADATA_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def evaluate_quality(metadata, previous):
    reasons = []

    if metadata["sample_count"] < MIN_MODEL_SAMPLES:
        reasons.append(f"sample_count {metadata['sample_count']} < {MIN_MODEL_SAMPLES}")
    if metadata["class_count"] < MIN_MODEL_CLASSES:
        reasons.append(f"class_count {metadata['class_count']} < {MIN_MODEL_CLASSES}")
    if metadata["accuracy"] < MIN_MODEL_ACCURACY:
        reasons.append(f"accuracy {metadata['accuracy']:.4f} < {MIN_MODEL_ACCURACY:.4f}")
    if metadata["precision_macro"] < MIN_MODEL_PRECISION:
        reasons.append(f"precision_macro {metadata['precision_macro']:.4f} < {MIN_MODEL_PRECISION:.4f}")

    if previous and previous.get("accepted", False):
        prev_acc = float(previous.get("accuracy", 0.0))
        prev_prec = float(previous.get("precision_macro", 0.0))
        if metadata["accuracy"] < (prev_acc - MAX_ACCURACY_DROP):
            reasons.append(
                f"accuracy drop too large ({metadata['accuracy']:.4f} < {prev_acc:.4f} - {MAX_ACCURACY_DROP:.4f})"
            )
        if metadata["precision_macro"] < (prev_prec - MAX_PRECISION_DROP):
            reasons.append(
                f"precision drop too large ({metadata['precision_macro']:.4f} < {prev_prec:.4f} - {MAX_PRECISION_DROP:.4f})"
            )

    return reasons


def atomic_replace(src, dst):
    os.replace(src, dst)


def save_model(model, algorithm, path):
    if algorithm == "lbph":
        model.write(path)
        return
    with open(path, "wb") as f:
        pickle.dump(model, f)


if __name__ == "__main__":
    os.makedirs(os.path.dirname(MODEL_PATH), exist_ok=True)
    os.makedirs(os.path.dirname(LABEL_ENCODER_PATH), exist_ok=True)
    create_dummy_data()

    faces, y = load_dataset()

    algorithm = FACE_ALGORITHM
    if algorithm == "lbph" and not has_lbph_support():
        print("[WARN] OpenCV LBPH not available in this environment, falling back to SVM.")
        algorithm = "svm"

    if len(y) < 2:
        print("[ERROR] Not enough face samples to train the model!")
        exit(1)

    class_count = len(np.unique(y))
    if class_count < 2 and algorithm == "svm":
        print("[WARN] Only one enrolled class found; injecting synthetic '__unknown__' class for SVM training.")
        faces, y = add_unknown_class_for_svm(faces, y)
        class_count = len(np.unique(y))
        if class_count < 2:
            print("[ERROR] Could not prepare enough classes for SVM training.")
            exit(1)

    print("[INFO] Encoding labels...")
    le = LabelEncoder()
    y_encoded = le.fit_transform(y)

    print(f"[INFO] Training model using algorithm={algorithm}...")
    if algorithm == "lbph":
        model, acc, prec = train_lbph(faces, y_encoded)
    else:
        model, acc, prec = train_svm(faces, y_encoded)

    print(f"[INFO] Model accuracy: {acc*100:.2f}%")
    print(f"[INFO] Model macro precision: {prec*100:.2f}%")

    metadata = {
        "timestamp_utc": datetime.utcnow().isoformat(timespec="seconds") + "Z",
        "algorithm": algorithm,
        "accuracy": acc,
        "precision_macro": prec,
        "sample_count": int(len(y)),
        "class_count": int(len(np.unique(y))),
        "classes": [str(c) for c in sorted(np.unique(y).tolist())],
        "model_path": MODEL_PATH,
        "encoder_path": LABEL_ENCODER_PATH,
        "lbph_confidence_max": LBPH_CONFIDENCE_MAX,
    }

    previous = load_existing_metadata()
    reject_reasons = evaluate_quality(metadata, previous)

    if reject_reasons:
        metadata["accepted"] = False
        metadata["rejected_reasons"] = reject_reasons
        print("[ERROR] New model rejected by quality gate:")
        for reason in reject_reasons:
            print(f"  - {reason}")
        with open(METADATA_PATH, "w", encoding="utf-8") as f:
            json.dump(metadata, f, indent=2)
        exit(2)

    metadata["accepted"] = True

    tmp_model_path = MODEL_PATH + ".tmp"
    tmp_encoder_path = LABEL_ENCODER_PATH + ".tmp"
    tmp_metadata_path = METADATA_PATH + ".tmp"

    print("[INFO] Saving candidate model and label encoder...")
    save_model(model, algorithm, tmp_model_path)
    with open(tmp_encoder_path, "wb") as f:
        pickle.dump(le, f)
    with open(tmp_metadata_path, "w", encoding="utf-8") as f:
        json.dump(metadata, f, indent=2)

    atomic_replace(tmp_model_path, MODEL_PATH)
    atomic_replace(tmp_encoder_path, LABEL_ENCODER_PATH)
    atomic_replace(tmp_metadata_path, METADATA_PATH)

    print("[INFO] Training completed successfully; production model updated.")
