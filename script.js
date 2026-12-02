const siteHeader = document.getElementById('siteHeader');
const menuToggle = document.querySelector('.menu-toggle');
const primaryNav = document.getElementById('primaryNav');
const contactForm = document.getElementById('contactForm');
const formStatus = document.getElementById('formStatus');
const currentYear = document.getElementById('currentYear');
const prefersReducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)');
const heroSlides = Array.from(document.querySelectorAll('.hero-slide'));
const isGitHubPages = window.location.hostname === 'vaishnavipadmawar.github.io';

if (isGitHubPages) {
  const adminLink = document.querySelector('.footer-bottom a[href="/admin"]');
  if (adminLink) {
    adminLink.remove();
  }
  window.setSiteText(
    formStatus,
    'This static site does not store enquiries. Submitting opens WhatsApp so you can review and send your message.'
  );
}

if (heroSlides.length > 1 && !prefersReducedMotion.matches) {
  let activeHeroSlide = 0;
  window.setInterval(() => {
    heroSlides[activeHeroSlide].classList.remove('is-active');
    activeHeroSlide = (activeHeroSlide + 1) % heroSlides.length;
    heroSlides[activeHeroSlide].classList.add('is-active');
  }, 8000);
}

const updateHeader = () => {
  siteHeader.classList.toggle('is-scrolled', window.scrollY > 24);
};

updateHeader();
window.addEventListener('scroll', updateHeader, { passive: true });

const closeMenu = () => {
  menuToggle.setAttribute('aria-expanded', 'false');
  menuToggle.setAttribute('aria-label', window.translateSiteText('Open navigation'));
  primaryNav.classList.remove('is-open');
};

menuToggle.addEventListener('click', () => {
  const isOpen = menuToggle.getAttribute('aria-expanded') === 'true';
  menuToggle.setAttribute('aria-expanded', String(!isOpen));
  menuToggle.setAttribute('aria-label', window.translateSiteText(isOpen ? 'Open navigation' : 'Close navigation'));
  primaryNav.classList.toggle('is-open', !isOpen);
});

primaryNav.addEventListener('click', (event) => {
  if (event.target instanceof Element && event.target.closest('a')) {
    closeMenu();
  }
});

document.addEventListener('keydown', (event) => {
  if (event.key === 'Escape' && menuToggle.getAttribute('aria-expanded') === 'true') {
    closeMenu();
    menuToggle.focus();
  }
});

currentYear.textContent = String(new Date().getFullYear());

const reviewCarousel = document.querySelector('.review-panel');
const reviewSlides = Array.from(document.querySelectorAll('.review-slide'));
const reviewCount = document.getElementById('reviewCount');
const reviewPrevious = document.getElementById('reviewPrevious');
const reviewNext = document.getElementById('reviewNext');

if (reviewCarousel && reviewSlides.length && reviewCount && reviewPrevious && reviewNext) {
  let activeReview = 0;
  let reviewTimer;

  const showReview = (index) => {
    activeReview = (index + reviewSlides.length) % reviewSlides.length;
    reviewSlides.forEach((slide, slideIndex) => {
      slide.hidden = slideIndex !== activeReview;
    });
    reviewCount.textContent = `${String(activeReview + 1).padStart(2, '0')} / ${String(reviewSlides.length).padStart(2, '0')}`;
  };

  const stopRotation = () => {
    window.clearInterval(reviewTimer);
  };

  const startRotation = () => {
    stopRotation();
    if (!prefersReducedMotion.matches
      && reviewSlides.length > 1
      && !reviewCarousel.matches(':hover')
      && !reviewCarousel.contains(document.activeElement)) {
      reviewTimer = window.setInterval(() => showReview(activeReview + 1), 7000);
    }
  };

  reviewPrevious.addEventListener('click', () => {
    showReview(activeReview - 1);
    startRotation();
  });
  reviewNext.addEventListener('click', () => {
    showReview(activeReview + 1);
    startRotation();
  });
  reviewCarousel.addEventListener('mouseenter', stopRotation);
  reviewCarousel.addEventListener('mouseleave', startRotation);
  reviewCarousel.addEventListener('focusin', stopRotation);
  reviewCarousel.addEventListener('focusout', (event) => {
    if (!(event.relatedTarget instanceof Node) || !reviewCarousel.contains(event.relatedTarget)) {
      startRotation();
    }
  });

  showReview(0);
  startRotation();
}

contactForm.addEventListener('submit', (event) => {
  event.preventDefault();

  const formData = new FormData(contactForm);
  const submitButton = contactForm.querySelector('button[type="submit"]');
  const setFormStatus = (message, state) => {
    window.setSiteText(formStatus, message);
    formStatus.classList.toggle('is-error', state === 'error');
    formStatus.classList.toggle('is-success', state === 'success');
  };

  if (isGitHubPages) {
    const message = [
      'Website enquiry for Padmawar Associates',
      `Name: ${formData.get('name')}`,
      `Email: ${formData.get('email')}`,
      `Project: ${formData.get('message')}`,
    ].join('\n');
    const whatsappUrl = `https://wa.me/918484948900?text=${encodeURIComponent(message)}`;
    const whatsappWindow = window.open(whatsappUrl, '_blank');
    if (whatsappWindow) {
      whatsappWindow.opener = null;
      setFormStatus('WhatsApp opened. Review your enquiry and send it there.', 'success');
    } else {
      window.location.assign(whatsappUrl);
    }
    return;
  }

  submitButton.disabled = true;
  setFormStatus('Sending your enquiry…', 'pending');

  fetch('/api/leads', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      name: formData.get('name'),
      email: formData.get('email'),
      message: formData.get('message'),
      website: formData.get('website'),
    }),
  })
    .then(async (response) => {
      const result = await response.json();
      if (!response.ok) {
        throw new Error(result.error || 'We could not send your enquiry. Please try again.');
      }
      contactForm.reset();
      setFormStatus('Thank you. Your enquiry has been received, and our team will be in touch.', 'success');
    })
    .catch((error) => {
      setFormStatus(error.message || 'We could not connect. Please try again or contact us on WhatsApp.', 'error');
    })
    .finally(() => {
      submitButton.disabled = false;
    });
});
