(() => {
	const ROOT_ID = "orb-ai-assistant";
	const API_URL = "http://localhost:8000/api/voice/text-query";
	const suggestions = [
		"Mere available stock ka summary do",
		"Aaj ke manufacturing work orders dikhao",
		"Mere ERPNext permissions kya hain?",
	];

	function element(tag, className, text) {
		const node = document.createElement(tag);
		if (className) node.className = className;
		if (text !== undefined) node.textContent = text;
		return node;
	}

	function mountAssistant() {
		if (!document.body || document.getElementById(ROOT_ID)) return;
		if (!window.frappe || frappe.session?.user === "Guest") return;

		const root = element("div");
		root.id = ROOT_ID;
		root.innerHTML = `
			<button class="orb-ai-launcher" type="button" aria-label="Open ORB AI assistant" aria-expanded="false">
				<span class="orb-ai-launcher-core" aria-hidden="true"></span>
				<span class="orb-ai-launcher-label">ORB</span>
			</button>
			<section class="orb-ai-panel" aria-label="ORB AI assistant" aria-hidden="true">
				<header class="orb-ai-header">
					<div class="orb-ai-brand-mark" aria-hidden="true"><span></span></div>
					<div class="orb-ai-heading"><strong>ORB Assistant</strong><span><i></i> ERPNext connected</span></div>
					<button class="orb-ai-close" type="button" aria-label="Close assistant">×</button>
				</header>
				<div class="orb-ai-greeting"><span class="orb-ai-eyebrow">ORBIS ERP · AI ASSISTANT</span><h2>Assalam-o-alaikum</h2><p>ERPNext ke bare mein poochhein ya koi kaam batayein.</p></div>
				<div class="orb-ai-messages" role="log" aria-live="polite" aria-label="Conversation">
					<div class="orb-ai-message orb-ai-message-assistant"><span class="orb-ai-message-label">ORB</span><div class="orb-ai-bubble">Main aapki Stock, Purchase, Manufacturing aur ERPNext tasks mein madad ke liye tayyar hoon.</div></div>
				</div>
				<div class="orb-ai-suggestions" aria-label="Try asking">
					${suggestions.map((text) => `<button type="button" class="orb-ai-suggestion" data-prompt="${text}">${text}</button>`).join("")}
				</div>
				<form class="orb-ai-composer">
					<textarea rows="1" aria-label="Message ORB" placeholder="Message ORB…" maxlength="2000"></textarea>
					<div class="orb-ai-composer-actions">
						<button class="orb-ai-mic" type="button" aria-label="Dictate a message" title="Speak a message">🎙</button>
						<span class="orb-ai-hint">Enter to send · Shift+Enter for new line</span>
						<button class="orb-ai-send" type="submit" aria-label="Send message" title="Send">↑</button>
					</div>
				</form>
				<div class="orb-ai-footer">AI responses can be mistaken. Review ERP actions before relying on them.</div>
			</section>`;
		document.body.appendChild(root);

		const launcher = root.querySelector(".orb-ai-launcher");
		const panel = root.querySelector(".orb-ai-panel");
		const closeButton = root.querySelector(".orb-ai-close");
		const form = root.querySelector(".orb-ai-composer");
		const input = form.querySelector("textarea");
		const sendButton = form.querySelector(".orb-ai-send");
		const micButton = form.querySelector(".orb-ai-mic");
		const messages = root.querySelector(".orb-ai-messages");
		const serviceLabel = root.querySelector(".orb-ai-heading > span");
		const serviceDot = serviceLabel.querySelector("i");
		fetch("http://localhost:8000/api/health", { credentials: "include" })
			.then((response) => {
				if (!response.ok) throw new Error("ORB service unavailable");
				serviceLabel.lastChild.textContent = " ORB AI online";
			})
			.catch(() => {
				serviceLabel.lastChild.textContent = " ORB AI offline";
				serviceDot.classList.add("orb-ai-offline");
			});

		const setOpen = (open) => {
			root.classList.toggle("orb-ai-open", open);
			launcher.setAttribute("aria-expanded", String(open));
			panel.setAttribute("aria-hidden", String(!open));
			if (open) window.setTimeout(() => input.focus(), 120);
		};
		launcher.addEventListener("click", () => setOpen(!root.classList.contains("orb-ai-open")));
		closeButton.addEventListener("click", () => setOpen(false));
		root.querySelectorAll(".orb-ai-suggestion").forEach((button) => {
			button.addEventListener("click", () => {
				input.value = button.dataset.prompt || "";
				input.focus();
			});
		});
		let activeAbortController = null;
		let activeRequestId = 0;
		let isProcessing = false;
		let pendingBubble = null;
		let requestStartTime = 0;
		const STOP_DEBOUNCE_MS = 400;

		const setProcessing = (processing) => {
			isProcessing = processing;
			root.classList.toggle("orb-ai-busy", processing);
			micButton.disabled = processing;
			micButton.setAttribute("title", processing ? "Dictation disabled while processing" : "Speak a message");
			if (processing) {
				requestStartTime = Date.now();
				sendButton.classList.add("orb-ai-stop");
				sendButton.textContent = "■";
				sendButton.setAttribute("aria-label", "Stop waiting for response");
				sendButton.setAttribute("title", "Stop");
				sendButton.disabled = false;
			} else {
				requestStartTime = 0;
				sendButton.classList.remove("orb-ai-stop");
				sendButton.textContent = "↑";
				sendButton.setAttribute("aria-label", "Send message");
				sendButton.setAttribute("title", "Send");
				sendButton.disabled = false;
				input.focus();
			}
		};

		const stopCurrentRequest = () => {
			if (!isProcessing) return;
			if (activeAbortController) {
				try {
					activeAbortController.abort();
				} catch (_) {}
				activeAbortController = null;
			}
			activeRequestId++; // Invalidate any delayed response from the aborted fetch
			if (pendingBubble && pendingBubble.parentNode) {
				pendingBubble.remove();
				pendingBubble = null;
			}
			appendMessage(
				messages,
				"assistant",
				"Stopped waiting for this response. The server may still be finishing the request; please try again shortly.",
				true
			);
			setProcessing(false);
		};

		sendButton.addEventListener("click", (event) => {
			if (isProcessing) {
				event.preventDefault();
				event.stopPropagation();
				if (Date.now() - requestStartTime < STOP_DEBOUNCE_MS) {
					return;
				}
				stopCurrentRequest();
			}
		});

		input.addEventListener("keydown", (event) => {
			if (event.key === "Enter" && !event.shiftKey) {
				event.preventDefault();
				if (isProcessing) return;
				form.requestSubmit();
			}
		});
		input.addEventListener("input", () => {
			input.style.height = "auto";
			input.style.height = `${Math.min(input.scrollHeight, 112)}px`;
		});
		micButton.addEventListener("click", () => startDictation(micButton, input));

		form.addEventListener("submit", async (event) => {
			event.preventDefault();
			if (isProcessing) return;
			const query = input.value.trim();
			if (!query) return;

			// Abort any active dictation
			if (micButton._activeRecognition) {
				try { micButton._activeRecognition.abort(); } catch (_) {}
				micButton._activeRecognition = null;
			}

			const requestId = ++activeRequestId;
			activeAbortController = new AbortController();

			input.value = "";
			input.style.height = "auto";
			appendMessage(messages, "user", query);
			pendingBubble = appendPending(messages);
			setProcessing(true);

			try {
				const response = await fetch(API_URL, {
					method: "POST",
					credentials: "include",
					headers: { "Content-Type": "application/json" },
					body: JSON.stringify({ query, session_id: getFrappeSessionId() }),
					signal: activeAbortController.signal,
				});

				let payload = null;
				try {
					payload = await response.json();
				} catch (_) {
					payload = null;
				}

				if (requestId !== activeRequestId) return; // Stale request check

				if (!response.ok) {
					const errorMsg =
						(payload && (payload.response_text || payload.detail || payload.reason)) ||
						`ORB service returned ${response.status}`;
					throw new Error(errorMsg);
				}

				if (pendingBubble && pendingBubble.parentNode) {
					pendingBubble.remove();
					pendingBubble = null;
				}
				appendMessage(messages, "assistant", payload?.response_text || "I couldn't prepare a response.");

				// Check for ambiguous record selection (Batch F14.2.1 UPDATE/DELETE Ambiguous Matches)
				const selectionData = payload?.selection_data || payload?.data?.selection_data;
				if (selectionData && (payload?.selection_required || payload?.data?.selection_required)) {
					renderRecordSelectionModal(panel, selectionData, (selectedRecordName) => {
						input.value = selectedRecordName;
						form.requestSubmit();
					}, () => {
						input.value = "cancel";
						form.requestSubmit();
					});
				}

				// Check for interactive form requirement (Batch F14.2 Universal CRUD Details Dialog)
				const formData = payload?.form_data || payload?.data?.form_data;
				if (formData && (payload?.form_required || payload?.data?.form_required)) {
					renderDetailsModal(panel, formData, (submittedData) => {
						if (submittedData && submittedData._action === "skip_optional") {
							input.value = "skip optional fields";
						} else {
							input.value = JSON.stringify(submittedData);
						}
						form.requestSubmit();
					}, () => {
						input.value = "cancel";
						form.requestSubmit();
					});
				}

				// Check for explicit confirmation requirement (Batch F14 Universal CRUD Final Confirmation)
				const pendingOp = payload?.pending_operation || payload?.data?.pending_operation;
				if (pendingOp && (payload?.confirmation_required || payload?.data?.confirmation_required)) {
					renderConfirmationModal(panel, pendingOp, (decision) => {
						input.value = decision;
						form.requestSubmit();
					});
				}
			} catch (error) {
				if (requestId !== activeRequestId) return; // Stale / aborted request check
				if (pendingBubble && pendingBubble.parentNode) {
					pendingBubble.remove();
					pendingBubble = null;
				}
				if (error.name === "AbortError") {
					// Already handled by stopCurrentRequest
					return;
				}
				const message = error instanceof TypeError
					? "ORB AI service se connection nahi ho raha. Docker mein ai-backend service check karein."
					: error.message;
				appendMessage(messages, "assistant", message, true);
			} finally {
				if (requestId === activeRequestId) {
					activeAbortController = null;
					pendingBubble = null;
					setProcessing(false);
				}
			}
		});
	}

	function getFrappeSessionId() {
		if (window.frappe?.session?.sid) return window.frappe.session.sid;
		const match = document.cookie.match(/(?:^|;\s*)sid=([^;]+)/);
		return match ? decodeURIComponent(match[1]) : null;
	}

	function appendMessage(container, role, text, isError = false) {
		const message = element("div", `orb-ai-message orb-ai-message-${role}${isError ? " orb-ai-error" : ""}`);
		message.appendChild(element("span", "orb-ai-message-label", role === "user" ? "YOU" : "ORB"));
		message.appendChild(element("div", "orb-ai-bubble", text));
		container.appendChild(message);
		container.scrollTop = container.scrollHeight;
		return message;
	}

	function closeModal(panel) {
		const existing = panel.querySelectorAll(".orb-ai-modal-overlay");
		existing.forEach((el) => el.remove());
	}

	function createModalContainer(panel, { title, badge, badgeClass, onClose }) {
		closeModal(panel);

		const overlay = element("div", "orb-ai-modal-overlay");
		const dialog = element("div", "orb-ai-modal-dialog");

		const header = element("div", "orb-ai-modal-header");
		const titleRow = element("div", "orb-ai-modal-title-row");
		if (badge) {
			const badgeEl = element("span", `orb-ai-confirm-badge ${badgeClass || "orb-ai-op-create"}`, badge);
			titleRow.appendChild(badgeEl);
		}
		const titleEl = element("strong", "", title);
		titleRow.appendChild(titleEl);
		header.appendChild(titleRow);

		const closeBtn = element("button", "orb-ai-modal-close", "×");
		closeBtn.type = "button";
		closeBtn.setAttribute("aria-label", "Close modal");
		closeBtn.addEventListener("click", () => {
			closeModal(panel);
			if (onClose) onClose();
		});
		header.appendChild(closeBtn);
		dialog.appendChild(header);

		const body = element("div", "orb-ai-modal-body");
		dialog.appendChild(body);

		const footer = element("div", "orb-ai-modal-footer");
		dialog.appendChild(footer);

		overlay.appendChild(dialog);
		panel.appendChild(overlay);

		return { overlay, dialog, body, footer, close: () => closeModal(panel) };
	}

	function renderConfirmationModal(panel, op, onAction) {
		const opType = (op.operation_type || "OPERATION").toUpperCase();
		const badgeClass = opType === "CREATE" ? "orb-ai-op-create" : (opType === "DELETE" ? "orb-ai-op-delete" : "orb-ai-op-update");

		const modal = createModalContainer(panel, {
			title: `Review ${opType} ${op.doctype || "Record"}`,
			badge: opType,
			badgeClass: badgeClass,
			onClose: () => onAction("no")
		});

		let detailsHtml = "";
		if (opType === "CREATE" && op.proposed_data) {
			detailsHtml = `<table><thead><tr><th>Field</th><th>Proposed Value</th></tr></thead><tbody>` +
				Object.entries(op.proposed_data).map(([k, v]) => `<tr><td><strong>${k}</strong></td><td>${v}</td></tr>`).join("") +
				`</tbody></table>`;
		} else if (opType === "UPDATE" && op.changes) {
			detailsHtml = `<table><thead><tr><th>Field</th><th>Current Value</th><th>New Value</th></tr></thead><tbody>` +
				Object.entries(op.changes).map(([k, [oldVal, newVal]]) => `<tr><td><strong>${k}</strong></td><td>${oldVal || "None"}</td><td><span style="color:#65e6cf;font-weight:600;">${newVal}</span></td></tr>`).join("") +
				`</tbody></table>`;
		} else if (opType === "DELETE") {
			detailsHtml = `
				<div class="orb-ai-confirm-warning">
					<div style="font-size:14px;font-weight:700;margin-bottom:6px;">⚠️ Permanently Delete Record</div>
					<div><strong>Record:</strong> ${op.docname || "Selected record"} (${op.doctype || "ERP Record"})</div>
					<div style="margin-top:8px;color:#fca5a5;">${op.consequences || "This action will permanently delete the record from ERPNext. This operation cannot be undone."}</div>
				</div>`;
		}

		modal.body.innerHTML = `
			<div class="orb-ai-confirm-details" style="padding:0;">
				<div style="margin-bottom:10px;color:#cbd5e1;font-size:13px;">${op.summary || "Please review and confirm the following ERPNext operation:"}</div>
				${detailsHtml}
			</div>
		`;

		const yesBtn = element("button", `orb-ai-confirm-btn ${opType === "DELETE" ? "orb-ai-btn-danger" : "orb-ai-btn-yes"}`, opType === "DELETE" ? "⚠️ Yes, Delete Permanently" : "[ Yes, Confirm Operation ]");
		yesBtn.type = "button";
		const noBtn = element("button", "orb-ai-confirm-btn orb-ai-btn-no", "[ Cancel ]");
		noBtn.type = "button";

		modal.footer.appendChild(yesBtn);
		modal.footer.appendChild(noBtn);

		const disableButtons = () => {
			yesBtn.disabled = true;
			noBtn.disabled = true;
		};

		yesBtn.addEventListener("click", () => {
			disableButtons();
			modal.close();
			onAction("yes");
		});

		noBtn.addEventListener("click", () => {
			disableButtons();
			modal.close();
			onAction("no");
		});

		return modal.dialog;
	}

	function renderDetailsModal(panel, formData, onSubmit, onCancel) {
		const doctype = formData.doctype || "Record";
		const operation = (formData.operation || "create").toLowerCase();
		const prefilled = formData.prefilled || {};
		const mandatory = formData.mandatory_fields || [];
		const optional = formData.optional_fields || [];

		const modal = createModalContainer(panel, {
			title: `${operation === "update" ? "Update" : "New"} ${doctype} Details`,
			badge: operation === "update" ? "UPDATE" : "FORM",
			badgeClass: operation === "update" ? "orb-ai-op-update" : "orb-ai-op-create",
			onClose: onCancel
		});

		const instructions = element("div", "orb-ai-form-instructions", "Please review and fill in the required fields. You can also use the mic to speak values.");
		modal.body.appendChild(instructions);

		const fieldRefs = [];

		const createFieldGroup = (field, isMandatory) => {
			const fn = field.fieldname;
			const label = field.label || fn;
			const ftype = field.fieldtype || "Data";
			const defaultVal = prefilled[fn] !== undefined ? prefilled[fn] : (field.default || "");
			const isReq = isMandatory && !field.default;

			const group = element("div", "orb-ai-form-group");
			const lbl = element("label", "orb-ai-form-label");
			lbl.innerHTML = `${label}${isReq ? ' <span class="orb-ai-required-star">*</span>' : ''}`;
			group.appendChild(lbl);

			const inputRow = element("div", "orb-ai-input-with-mic");

			let inputEl;
			if (ftype === "Select" && field.options && Array.isArray(field.options)) {
				inputEl = element("select", "orb-ai-form-input");
				inputEl.name = fn;
				field.options.forEach((opt) => {
					const optEl = element("option", "", opt);
					optEl.value = opt;
					if (opt === defaultVal) optEl.selected = true;
					inputEl.appendChild(optEl);
				});
			} else {
				inputEl = element("input", "orb-ai-form-input");
				inputEl.name = fn;
				inputEl.type = (ftype === "Date") ? "date" : ((ftype === "Float" || ftype === "Currency" || ftype === "Int") ? "number" : "text");
				inputEl.value = defaultVal;
				inputEl.placeholder = isReq ? `Enter ${label} (required)` : `Optional ${label.toLowerCase()}`;
				if (isReq) inputEl.required = true;
			}
			inputRow.appendChild(inputEl);

			group.appendChild(inputRow);

			const errorEl = element("div", "orb-ai-field-error-msg", `${label} is required.`);
			group.appendChild(errorEl);

			inputEl.addEventListener("input", () => {
				inputEl.classList.remove("orb-ai-input-error");
				errorEl.classList.remove("orb-ai-visible");
			});

			return { group, inputEl, errorEl, isReq, label };
		};

		mandatory.forEach((field) => {
			const ref = createFieldGroup(field, true);
			modal.body.appendChild(ref.group);
			fieldRefs.push(ref);
		});

		if (optional.length > 0) {
			const detailsEl = element("details", "orb-ai-form-optional-accordion");
			const summaryEl = element("summary", "orb-ai-form-optional-summary", "+ Additional Fields (Optional)");
			detailsEl.appendChild(summaryEl);

			const optionalContainer = element("div", "orb-ai-form-optional-body");
			optional.forEach((field) => {
				const ref = createFieldGroup(field, false);
				optionalContainer.appendChild(ref.group);
				fieldRefs.push(ref);
			});
			detailsEl.appendChild(optionalContainer);
			modal.body.appendChild(detailsEl);
		}

		const submitBtn = element("button", "orb-ai-confirm-btn orb-ai-btn-yes", "[ Review & Confirm ]");
		submitBtn.type = "button";

		let skipBtn = null;
		if (optional.length > 0) {
			skipBtn = element("button", "orb-ai-confirm-btn orb-ai-btn-skip", "[ Skip Optional ]");
			skipBtn.type = "button";
		}

		const cancelBtn = element("button", "orb-ai-confirm-btn orb-ai-btn-no", "[ Cancel ]");
		cancelBtn.type = "button";

		modal.footer.appendChild(submitBtn);
		if (skipBtn) modal.footer.appendChild(skipBtn);
		modal.footer.appendChild(cancelBtn);

		submitBtn.addEventListener("click", () => {
			const payload = {};
			let hasError = false;
			let firstErrorInput = null;

			for (const ref of fieldRefs) {
				const val = (ref.inputEl.value || "").trim();
				if (ref.isReq && !val) {
					ref.inputEl.classList.add("orb-ai-input-error");
					if (ref.errorEl) ref.errorEl.classList.add("orb-ai-visible");
					if (!firstErrorInput) firstErrorInput = ref.inputEl;
					hasError = true;
				} else {
					ref.inputEl.classList.remove("orb-ai-input-error");
					if (ref.errorEl) ref.errorEl.classList.remove("orb-ai-visible");
				}
				if (val) {
					payload[ref.inputEl.name] = val;
				}
			}

			if (hasError) {
				if (firstErrorInput) firstErrorInput.focus();
				return;
			}

			submitBtn.disabled = true;
			if (skipBtn) skipBtn.disabled = true;
			cancelBtn.disabled = true;
			modal.close();
			onSubmit(payload);
		});

		if (skipBtn) {
			skipBtn.addEventListener("click", () => {
				submitBtn.disabled = true;
				skipBtn.disabled = true;
				cancelBtn.disabled = true;
				modal.close();
				onSubmit({ _action: "skip_optional" });
			});
		}

		cancelBtn.addEventListener("click", () => {
			submitBtn.disabled = true;
			if (skipBtn) skipBtn.disabled = true;
			cancelBtn.disabled = true;
			modal.close();
			onCancel();
		});

		return modal.dialog;
	}

	function renderRecordSelectionModal(panel, selectionData, onSelect, onCancel) {
		const doctype = selectionData.doctype || "Record";
		const matches = selectionData.matches || [];

		const modal = createModalContainer(panel, {
			title: `Select ${doctype} Record`,
			badge: "SELECT",
			badgeClass: "orb-ai-op-update",
			onClose: onCancel
		});

		const instructions = element("div", "orb-ai-form-instructions", selectionData.prompt || `Multiple ${doctype} records match your request. Please select the intended record:`);
		modal.body.appendChild(instructions);

		matches.forEach((item) => {
			const itemEl = element("div", "orb-ai-select-item");
			const recordName = item.name || item;
			const details = item.title || item.details || item.supplier_name || item.customer_name || item.item_name || "";

			const titleEl = element("div", "orb-ai-select-item-title", recordName);
			itemEl.appendChild(titleEl);

			if (details && details !== recordName) {
				const subEl = element("div", "orb-ai-select-item-subtitle", details);
				itemEl.appendChild(subEl);
			}

			itemEl.addEventListener("click", () => {
				modal.close();
				onSelect(recordName);
			});

			modal.body.appendChild(itemEl);
		});

		const cancelBtn = element("button", "orb-ai-confirm-btn orb-ai-btn-no", "[ Cancel ]");
		cancelBtn.type = "button";
		modal.footer.appendChild(cancelBtn);

		cancelBtn.addEventListener("click", () => {
			modal.close();
			onCancel();
		});

		return modal.dialog;
	}

	function appendPending(container) {
		const pending = element("div", "orb-ai-message orb-ai-message-assistant orb-ai-pending");
		pending.appendChild(element("span", "orb-ai-message-label", "ORB"));
		const bubble = element("div", "orb-ai-bubble");
		bubble.innerHTML = "<span></span><span></span><span></span>";
		pending.appendChild(bubble);
		container.appendChild(pending);
		container.scrollTop = container.scrollHeight;
		return pending;
	}

	function startDictation(button, input) {
		if (button.disabled) return;
		const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
		if (!SpeechRecognition) {
			input.placeholder = "Voice input isn't supported in this browser. Type your message instead.";
			return;
		}
		if (button._activeRecognition) {
			try { button._activeRecognition.abort(); } catch (_) {}
			button._activeRecognition = null;
		}
		const recognition = new SpeechRecognition();
		button._activeRecognition = recognition;
		recognition.lang = navigator.language || "en-US";
		recognition.interimResults = false;
		recognition.maxAlternatives = 1;
		button.classList.add("orb-ai-listening");
		button.setAttribute("aria-label", "Listening");
		recognition.onresult = (event) => {
			input.value = event.results[0][0].transcript;
			input.dispatchEvent(new Event("input", { bubbles: true }));
			input.focus();
		};
		recognition.onerror = () => {
			input.placeholder = "Mic access nahi mila. Type karke message bhejein.";
		};
		recognition.onend = () => {
			button._activeRecognition = null;
			button.classList.remove("orb-ai-listening");
			button.setAttribute("aria-label", "Dictate a message");
		};
		recognition.start();
	}

	function boot() {
		mountAssistant();
		if (!document.getElementById(ROOT_ID)) {
			let attempts = 0;
			const timer = window.setInterval(() => {
				mountAssistant();
				if (document.getElementById(ROOT_ID) || ++attempts > 40) window.clearInterval(timer);
			}, 250);
		}
	}

	if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", boot, { once: true });
	else boot();
	if (window.frappe?.router?.on) frappe.router.on("change", mountAssistant);
})();
