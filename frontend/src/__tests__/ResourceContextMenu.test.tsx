import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ResourceContextMenu } from "../preview/ResourceContextMenu";

const actions = () => ({
  onClose: vi.fn(),
  onRename: vi.fn(),
  onCopyPath: vi.fn(),
  onCopyRelativePath: vi.fn(),
  onDelete: vi.fn(),
  onOpenExternally: vi.fn(),
  onRecognizeImage: vi.fn(),
});

describe("ResourceContextMenu image recognition", () => {
  it("offers recognition for supported project images and invokes the callback", () => {
    const callbacks = actions();
    render(<ResourceContextMenu
      item={{ name: "diagram.webp", path: "assets/diagram.webp", kind: "file" }}
      position={{ x: 20, y: 20 }}
      {...callbacks}
    />);

    fireEvent.click(screen.getByRole("menuitem", { name: "Recognize image" }));
    expect(callbacks.onRecognizeImage).toHaveBeenCalledOnce();
  });

  it("keeps recognition visible but disabled when the selected model is text-only", () => {
    const callbacks = actions();
    render(<ResourceContextMenu
      item={{ name: "diagram.png", path: "diagram.png", kind: "file" }}
      position={{ x: 20, y: 20 }}
      imageRecognitionDisabled
      {...callbacks}
    />);

    expect(screen.getByRole("menuitem", { name: "Recognize image" })).toBeDisabled();
  });

  it("offers relative path copying and invokes the callback", () => {
    const callbacks = actions();
    render(<ResourceContextMenu
      item={{ name: "diagram.webp", path: "assets/diagram.webp", kind: "file" }}
      position={{ x: 20, y: 20 }}
      {...callbacks}
    />);

    fireEvent.click(screen.getByRole("menuitem", { name: "Copy relative path" }));
    expect(callbacks.onCopyRelativePath).toHaveBeenCalledOnce();
  });
});
