// A two-step button: the first press arms it (red, "Confirm …") for 5 s; the second runs it.
import { useFaceEditor } from './useFaceEditor';

interface Props {
  id: string;
  label: string;
  sure: string;
  onConfirm: () => void;
}

export function ConfirmButton({ id, label, sure, onConfirm }: Props) {
  const editor = useFaceEditor();
  const armed = editor.confirm === id;
  return (
    <button
      type="button"
      className={armed ? 'danger' : 'secondary'}
      data-confirm={id}
      onClick={() => {
        if (!armed) {
          editor.arm(id);
          return;
        }
        editor.disarm();
        onConfirm();
      }}
    >
      {armed ? sure : label}
    </button>
  );
}
