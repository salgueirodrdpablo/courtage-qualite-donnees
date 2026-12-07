SELECT
    a.Name,
    a.Id,
    a.CreatedDate
FROM staging_account a
WHERE a.Id NOT LIKE '001CIE0000%'
  AND a.Name NOT LIKE '%SAMPLE%'
  AND a.Name NOT LIKE '%test%'
  AND a.Name NOT LIKE '%inacti%'
  AND a.CreatedDate >= '2023-09-01T07:16:31.000+0000'
  AND a.Decede__pc = '0'
  AND a.Statut_du_Compte__c IN (
      'Actif',
      'Ne_pas_contacter',
      'À l''étranger',
      'En négociation'
  )
  AND (
      a.Correspondance__c IS NULL
      OR a.Correspondance__c = 'E-mail'
  )
  AND COALESCE(
      a.Phone,
      a.Telephone_Mobile_2__c,
      a.PersonHomePhone,
      a.PersonMobilePhone,
      a.Adresse_e_mail_secondaire__c,
      a.Business_Email__c,
      a.PersonEmail
  ) IS NULL

  -- Aucun contact associé contactable
  AND NOT EXISTS (
      SELECT 1
      FROM staging_contact c
      WHERE c.AccountId = a.Id
        AND COALESCE(
                c.Phone,
                c.HomePhone,
                c.MobilePhone,
                c.Email
            ) IS NOT NULL
  )
  
	-- 1. Cas où le compte courant est le compte Principal
	AND NOT EXISTS (
		SELECT 1 FROM staging_accountpartner ap
		JOIN staging_account a2 ON a2.Id = ap.Secondary_Account__c
		WHERE ap.Primary_Account__c = a.Id
		  AND ( (a2.Correspondance__c IS NOT NULL AND a2.Correspondance__c <> 'E-mail')
				OR COALESCE(a2.Phone, a2.Telephone_Mobile_2__c, a2.PersonHomePhone, a2.PersonMobilePhone, a2.Adresse_e_mail_secondaire__c, a2.Business_Email__c, a2.PersonEmail) IS NOT NULL )
	)
	-- 2. Cas où le compte courant est le compte Secondaire
	AND NOT EXISTS (
		SELECT 1 FROM staging_accountpartner ap
		JOIN staging_account a2 ON a2.Id = ap.Primary_Account__c
		WHERE ap.Secondary_Account__c = a.Id
		  AND ( (a2.Correspondance__c IS NOT NULL AND a2.Correspondance__c <> 'E-mail')
				OR COALESCE(a2.Phone, a2.Telephone_Mobile_2__c, a2.PersonHomePhone, a2.PersonMobilePhone, a2.Adresse_e_mail_secondaire__c, a2.Business_Email__c, a2.PersonEmail) IS NOT NULL )
	)