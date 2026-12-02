document.addEventListener("DOMContentLoaded", function () {
    initSidebarToggle();
    initPdfUploadPicker();
    initQuestionComposer();
    initBfcacheReset();
    scrollChatToLatest();
});

/**
 * Reset stale submission/loading states when restored from browser back-forward cache (bfcache).
 */
function initBfcacheReset() {
    window.addEventListener("pageshow", function (event) {
        if (!event.persisted) {
            return;
        }

        resetFormSubmissionState("upload-form", "upload-submit-btn");
        resetFormSubmissionState("ask-form", "ask-submit-btn");
    });
}

function resetFormSubmissionState(formId, buttonId) {
    var form = document.getElementById(formId);
    var button = document.getElementById(buttonId);

    if (form) {
        delete form.dataset.submitting;
    }
    if (button) {
        button.disabled = false;
        if (button.dataset.originalLabel) {
            while (button.firstChild) {
                button.removeChild(button.firstChild);
            }
            button.appendChild(document.createTextNode(button.dataset.originalLabel));
        }
    }
}

/**
 * Collapsible sidebar drawer for mobile screens with keyboard focus and inert management.
 * Desktop sidebar remains always visible and focusable.
 */
function initSidebarToggle() {
    var sidebar = document.getElementById("sidebar");
    var toggleBtn = document.getElementById("sidebar-toggle");
    var closeBtn = document.getElementById("sidebar-close");
    var backdrop = document.getElementById("sidebar-backdrop");

    if (!sidebar || !toggleBtn) {
        return;
    }

    var mobileQuery = window.matchMedia("(max-width: 820px)");

    function syncSidebarForViewport() {
        if (mobileQuery.matches) {
            var isOpen = sidebar.classList.contains("is-open");
            sidebar.inert = !isOpen;
            if (isOpen) {
                sidebar.removeAttribute("aria-hidden");
            } else {
                sidebar.setAttribute("aria-hidden", "true");
            }
        } else {
            sidebar.classList.remove("is-open");
            sidebar.inert = false;
            sidebar.removeAttribute("aria-hidden");
            if (backdrop) {
                backdrop.classList.remove("is-visible");
            }
            toggleBtn.setAttribute("aria-expanded", "false");
        }
    }

    function openSidebar() {
        sidebar.classList.add("is-open");
        sidebar.inert = false;
        sidebar.removeAttribute("aria-hidden");
        if (backdrop) {
            backdrop.classList.add("is-visible");
        }
        toggleBtn.setAttribute("aria-expanded", "true");

        var focusTarget = closeBtn || sidebar.querySelector("button, a[href]");
        if (focusTarget) {
            focusTarget.focus();
        }
    }

    function closeSidebar(restoreFocus) {
        sidebar.classList.remove("is-open");
        if (mobileQuery.matches) {
            sidebar.inert = true;
            sidebar.setAttribute("aria-hidden", "true");
        }
        if (backdrop) {
            backdrop.classList.remove("is-visible");
        }
        toggleBtn.setAttribute("aria-expanded", "false");

        if (restoreFocus) {
            toggleBtn.focus();
        }
    }

    syncSidebarForViewport();
    if (typeof mobileQuery.addEventListener === "function") {
        mobileQuery.addEventListener("change", syncSidebarForViewport);
    } else if (typeof mobileQuery.addListener === "function") {
        mobileQuery.addListener(syncSidebarForViewport);
    }

    toggleBtn.addEventListener("click", function () {
        if (sidebar.classList.contains("is-open")) {
            closeSidebar(true);
        } else {
            openSidebar();
        }
    });

    if (closeBtn) {
        closeBtn.addEventListener("click", function () {
            closeSidebar(true);
        });
    }
    if (backdrop) {
        backdrop.addEventListener("click", function () {
            closeSidebar(true);
        });
    }

    document.addEventListener("keydown", function (event) {
        if (event.key === "Escape" && sidebar.classList.contains("is-open")) {
            closeSidebar(true);
        }
    });
}

/**
 * Client-side PDF preview, count/extension warnings, drag-and-drop, and loading state.
 * Server-side validation remains authoritative.
 */
function initPdfUploadPicker() {
    var uploadForm = document.getElementById("upload-form");
    var fileInput = document.getElementById("pdfs");
    var dropzone = document.getElementById("pdf-dropzone");
    var previewList = document.getElementById("file-preview-list");
    var statusBox = document.getElementById("file-status");
    var uploadBtn = document.getElementById("upload-submit-btn");

    if (!uploadForm || !fileInput || !previewList || !statusBox) {
        return;
    }

    function formatSize(bytes) {
        if (bytes < 1024) {
            return bytes + " B";
        }
        var kb = bytes / 1024;
        if (kb < 1024) {
            return kb.toFixed(1) + " KB";
        }
        return (kb / 1024).toFixed(2) + " MB";
    }

    function renderSelectedFiles(files) {
        // Clear previous items safely
        while (previewList.firstChild) {
            previewList.removeChild(previewList.firstChild);
        }

        if (!files || files.length === 0) {
            statusBox.className = "file-status is-neutral";
            statusBox.textContent = "Select 2 to 3 PDF files to start a new chat.";
            return;
        }

        var invalidNames = [];
        var emptyNames = [];

        for (var i = 0; i < files.length; i++) {
            var file = files[i];
            var item = document.createElement("li");
            item.className = "file-preview-item";

            var nameSpan = document.createElement("span");
            nameSpan.className = "file-preview-name";
            nameSpan.textContent = file.name;

            var sizeSpan = document.createElement("span");
            sizeSpan.className = "file-preview-size";
            sizeSpan.textContent = formatSize(file.size);

            item.appendChild(nameSpan);
            item.appendChild(sizeSpan);
            previewList.appendChild(item);

            if (!file.name.toLowerCase().endsWith(".pdf")) {
                invalidNames.push(file.name);
            } else if (file.size === 0) {
                emptyNames.push(file.name);
            }
        }

        if (invalidNames.length > 0) {
            statusBox.className = "file-status is-warning";
            statusBox.textContent =
                "Unsupported file type detected (" +
                invalidNames.join(", ") +
                "). Only .pdf files are allowed.";
        } else if (emptyNames.length > 0) {
            statusBox.className = "file-status is-warning";
            statusBox.textContent =
                "Empty file detected (" +
                emptyNames.join(", ") +
                "). Please choose non-empty PDFs.";
        } else if (files.length < 2) {
            statusBox.className = "file-status is-warning";
            statusBox.textContent =
                "Please select at least 2 PDF files (currently " +
                files.length +
                " selected).";
        } else if (files.length > 3) {
            statusBox.className = "file-status is-warning";
            statusBox.textContent =
                "Maximum 3 PDF files allowed at once (currently " +
                files.length +
                " selected).";
        } else {
            statusBox.className = "file-status is-valid";
            statusBox.textContent =
                files.length + " PDF files selected and ready to upload.";
        }
    }

    fileInput.addEventListener("change", function () {
        renderSelectedFiles(fileInput.files);
    });

    if (dropzone) {
        ["dragenter", "dragover"].forEach(function (evtName) {
            dropzone.addEventListener(evtName, function (event) {
                event.preventDefault();
                event.stopPropagation();
                dropzone.classList.add("is-dragover");
            });
        });

        ["dragleave", "drop"].forEach(function (evtName) {
            dropzone.addEventListener(evtName, function (event) {
                event.preventDefault();
                event.stopPropagation();
                dropzone.classList.remove("is-dragover");
            });
        });

        dropzone.addEventListener("drop", function (event) {
            var droppedFiles = event.dataTransfer && event.dataTransfer.files;
            if (!droppedFiles || droppedFiles.length === 0) {
                return;
            }
            if (typeof DataTransfer !== "undefined") {
                var dt = new DataTransfer();
                for (var i = 0; i < droppedFiles.length; i++) {
                    dt.items.add(droppedFiles[i]);
                }
                fileInput.files = dt.files;
            }
            renderSelectedFiles(fileInput.files);
        });
    }

    uploadForm.addEventListener("submit", function (event) {
        if (uploadForm.dataset.submitting === "true") {
            event.preventDefault();
            return;
        }
        uploadForm.dataset.submitting = "true";
        if (uploadBtn) {
            setButtonLoading(uploadBtn, "Uploading & processing PDFs...");
        }
    });
}

/**
 * Auto-expanding question textarea, Enter to submit / Shift+Enter newline,
 * and loading state + double-submit prevention.
 */
function initQuestionComposer() {
    var askForm = document.getElementById("ask-form");
    var textarea = document.getElementById("question");
    var askBtn = document.getElementById("ask-submit-btn");

    if (!askForm || !textarea) {
        return;
    }

    function autoResize() {
        textarea.style.height = "auto";
        var nextHeight = Math.min(textarea.scrollHeight, 160);
        textarea.style.height = Math.max(44, nextHeight) + "px";
    }

    autoResize();
    textarea.addEventListener("input", autoResize);

    textarea.addEventListener("keydown", function (event) {
        if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
            event.preventDefault();
            if (textarea.value.trim().length > 0 && askForm.dataset.submitting !== "true") {
                if (typeof askForm.requestSubmit === "function") {
                    askForm.requestSubmit();
                } else {
                    askForm.submit();
                }
            }
        }
    });

    askForm.addEventListener("submit", function (event) {
        if (askForm.dataset.submitting === "true") {
            event.preventDefault();
            return;
        }
        if (textarea.value.trim().length === 0) {
            event.preventDefault();
            return;
        }
        askForm.dataset.submitting = "true";
        if (askBtn) {
            setButtonLoading(askBtn, "Searching & verifying...");
        }
    });
}

/**
 * Scroll active conversation container to the bottom so the latest turn is visible.
 */
function scrollChatToLatest() {
    var thread = document.getElementById("chat-thread");
    if (thread) {
        thread.scrollTop = thread.scrollHeight;
    }
}

/**
 * Replace button content safely with a spinner and loading label.
 */
function setButtonLoading(button, labelText) {
    if (!button.dataset.originalLabel) {
        button.dataset.originalLabel = button.textContent.trim();
    }
    button.disabled = true;
    while (button.firstChild) {
        button.removeChild(button.firstChild);
    }

    var spinner = document.createElement("span");
    spinner.className = "spinner";
    spinner.setAttribute("aria-hidden", "true");

    var textNode = document.createTextNode(" " + labelText);
    button.appendChild(spinner);
    button.appendChild(textNode);
}
